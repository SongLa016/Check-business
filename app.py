import os
import sys
import json
import uuid
import time
import asyncio
import subprocess
from typing import List, Optional, Dict, Any, Literal
from fastapi import FastAPI, Request, BackgroundTasks, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from business_checker import check_business

from sheerid_checker import (
    EDGE_EXECUTABLE,
    parse_account_line,
    check_account_sheerid,
    get_totp_info,
    extract_sheerid_id,
    SCREENSHOTS_DIR
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DATA_FILE = os.path.join(DATA_DIR, "accounts.json")
INDEX_HTML = os.path.join(BASE_DIR, "templates", "index.html")

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(SCREENSHOTS_DIR, exist_ok=True)

app = FastAPI(title="ChatGPT SheerID Student Filter & Manager")
app.mount("/screenshots", StaticFiles(directory=SCREENSHOTS_DIR), name="screenshots")

# In-memory progress tracking
check_progress = {
    "is_running": False,
    "mode": "student",
    "current_index": 0,
    "total": 0,
    "current_account": "",
    "stop_requested": False
}

def load_accounts() -> List[Dict[str, Any]]:
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def save_accounts(accounts: List[Dict[str, Any]]) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(accounts, f, ensure_ascii=False, indent=2)

class BulkImportRequest(BaseModel):
    raw_text: str
    check_mode: Literal["student", "business"] = "student"
    append_mode: bool = True
    auto_start_check: bool = False
    headless: bool = False

class SingleCheckRequest(BaseModel):
    account_id: str
    headless: bool = False

class StatusUpdateRequest(BaseModel):
    status: str
    notes: Optional[str] = None

class BatchCheckRequest(BaseModel):
    account_ids: Optional[List[str]] = None
    only_pending: bool = True
    headless: bool = False

@app.get("/", response_class=FileResponse)
async def serve_index():
    return FileResponse(INDEX_HTML)

@app.get("/api/accounts")
async def get_accounts():
    accounts = load_accounts()
    
    stats = {
        "total": len(accounts),
        "eligible": 0,
        "claimed": 0,
        "verified": 0,
        "expired": 0,
        "login_error": 0,
        "pending": 0,
        "other": 0
    }
    business_stats = {
        "eligible": 0,
        "ineligible": 0,
        "review": 0,
        "pending": 0
    }
    
    for acc in accounts:
        two_fa = acc.get("two_fa", "")
        acc["live_totp"] = get_totp_info(two_fa)
        acc["verification_id"] = extract_sheerid_id(acc.get("link", ""))
        
        status = acc.get("status", "pending")
        if status == "eligible":
            stats["eligible"] += 1
        elif status == "claimed":
            stats["claimed"] += 1
        elif status == "verified":
            stats["verified"] += 1
        elif status in ("expired", "limit_reached"):
            stats["expired"] += 1
        elif status in ("login_error", "wrong_password"):
            stats["login_error"] += 1
        elif status in ("pending", "pending_login"):
            stats["pending"] += 1
        else:
            stats["other"] += 1

        biz = acc.get("business")
        if isinstance(biz, dict) and biz.get("status") == "review":
            biz["status"] = "ineligible"
            biz["label"] = "KHÔNG ĐẠT"
            if biz.get("details") == "Thẻ giá chưa đủ dấu hiệu để kết luận.":
                biz["details"] = "Không có Business Free."
            biz["needs_manual"] = True

        biz_status = (biz or {}).get("status", "pending")
        if biz_status in business_stats:
            business_stats[biz_status] += 1
        else:
            business_stats["pending"] += 1

    return {
        "accounts": accounts,
        "stats": stats,
        "business_stats": business_stats,
        "progress": check_progress
    }

def run_batch_checker_sync(account_ids: Optional[List[str]], only_pending: bool, headless: bool = False):
    global check_progress
    accounts = load_accounts()
    
    targets = []
    for idx, acc in enumerate(accounts):
        if account_ids and acc["id"] not in account_ids:
            continue
        if only_pending and acc.get("status") not in ("pending", "pending_login", "unknown"):
            continue
        targets.append(idx)

    check_progress["is_running"] = True
    check_progress["mode"] = "student"
    check_progress["total"] = len(targets)
    check_progress["current_index"] = 0
    check_progress["stop_requested"] = False

    try:
        for step, acc_idx in enumerate(targets):
            if check_progress["stop_requested"]:
                break

            acc = accounts[acc_idx]
            check_progress["current_index"] = step + 1
            check_progress["current_account"] = acc.get("account", "")

            # Run automated check
            res = check_account_sheerid(acc, use_browser_fallback=True, headless=headless)
            acc["status"] = res.get("status", "unknown")
            acc["status_label"] = res.get("status_label", "Chưa xác định")
            acc["badge_color"] = res.get("badge_color", "gray")
            acc["details"] = res.get("details", "")
            acc["last_checked"] = time.strftime("%Y-%m-%d %H:%M:%S")
            if res.get("screenshot"):
                acc["screenshot"] = res["screenshot"]
            if res.get("verification_id"):
                acc["verification_id"] = res["verification_id"]

            save_accounts(accounts)
            time.sleep(1.0)

    finally:
        check_progress["is_running"] = False
        check_progress["current_account"] = ""
        check_progress["stop_requested"] = False

@app.post("/api/accounts/bulk")
async def bulk_import(req: BulkImportRequest, background_tasks: BackgroundTasks):
    if req.auto_start_check and check_progress["is_running"]:
        raise HTTPException(409, "Đang chạy một lượt kiểm tra")
    lines = req.raw_text.strip().splitlines()
    is_business_mode = req.check_mode == "business"
    business = is_business_mode and req.auto_start_check
    existing_accounts = load_accounts() if req.append_mode or business else []
    existing_emails = {acc.get("account", "").lower(): acc for acc in existing_accounts}
    
    added_count = 0
    skipped_count = 0
    new_ids = []
    submitted_ids = []
    seen_submitted = set()
    
    for line in lines:
        parsed = parse_account_line(line, default_link="" if is_business_mode else "https://chatgpt.com/students/2026")
        if not parsed or not parsed["account"]:
            continue
            
        email_key = parsed["account"].lower()
        if (business or req.append_mode) and email_key in existing_emails:
            existing = existing_emails[email_key]
            if parsed["password"]:
                existing["password"] = parsed["password"]
            if parsed["two_fa"]:
                existing["two_fa"] = parsed["two_fa"]
            if parsed["link"]:
                existing["link"] = parsed["link"]
            if existing["id"] not in seen_submitted:
                submitted_ids.append(existing["id"])
                seen_submitted.add(existing["id"])
            skipped_count += 1
            continue

        account_id = f"acc_{uuid.uuid4().hex[:8]}"
        account_item = {
            "id": account_id,
            "account": parsed["account"],
            "password": parsed["password"],
            "two_fa": parsed["two_fa"],
            "link": parsed["link"],
            "status": "pending",
            "status_label": "Chưa kiểm tra",
            "badge_color": "gray",
            "details": "Chờ kiểm tra Business" if is_business_mode else "Chờ quét tự động",
            "notes": "",
            "screenshot": None,
            "last_checked": None,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S")
        }
        if is_business_mode:
            account_item["business"] = {
                "status": "pending",
                "label": "Chưa kiểm tra",
                "details": "Đang chờ kiểm tra Business",
                "screenshot": None
            }
        
        existing_accounts.append(account_item)
        existing_emails[email_key] = account_item
        new_ids.append(account_id)
        submitted_ids.append(account_id)
        seen_submitted.add(account_id)
        added_count += 1

    save_accounts(existing_accounts)

    if business:
        return await start_business(BatchCheckRequest(account_ids=submitted_ids, headless=req.headless), background_tasks)
    if req.auto_start_check and new_ids:
        check_progress["is_running"] = True
        check_progress["mode"] = "student"
        background_tasks.add_task(
            run_batch_checker_sync,
            new_ids,
            True,
            req.headless
        )

    return {
        "success": True,
        "added": added_count,
        "skipped": skipped_count,
        "total": len(existing_accounts)
    }

@app.post("/api/accounts/check-single")
async def check_single(req: SingleCheckRequest):
    accounts = load_accounts()
    target_idx = None
    for idx, acc in enumerate(accounts):
        if acc["id"] == req.account_id:
            target_idx = idx
            break

    if target_idx is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản")

    acc = accounts[target_idx]
    result = check_account_sheerid(acc, use_browser_fallback=True, headless=req.headless)

    acc["status"] = result.get("status", "unknown")
    acc["status_label"] = result.get("status_label", "Chưa xác định")
    acc["badge_color"] = result.get("badge_color", "gray")
    acc["details"] = result.get("details", "")
    acc["last_checked"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if result.get("screenshot"):
        acc["screenshot"] = result["screenshot"]
    if result.get("verification_id"):
        acc["verification_id"] = result["verification_id"]

    save_accounts(accounts)
    acc["live_totp"] = get_totp_info(acc.get("two_fa", ""))
    return {"success": True, "account": acc}

@app.post("/api/accounts/check-batch")
async def start_batch_check(req: BatchCheckRequest, background_tasks: BackgroundTasks):
    global check_progress
    if check_progress["is_running"]:
        return {"success": False, "message": "Tiến trình kiểm tra đang chạy rồi!"}

    check_progress["is_running"] = True
    check_progress["mode"] = "student"
    background_tasks.add_task(
        run_batch_checker_sync,
        req.account_ids,
        req.only_pending,
        req.headless
    )
    return {"success": True, "message": "Đã bắt đầu tự động đăng nhập & kiểm tra hàng loạt trong nền"}

async def run_business_batch(targets, headless):
    try:
        for index, target in enumerate(targets, start=1):
            if check_progress["stop_requested"]:
                break
            check_progress.update(current_index=index, current_account=target["account"])
            outcome = await asyncio.to_thread(check_business, target, headless)
            accounts = load_accounts()
            current = next((item for item in accounts if item["id"] == target["id"]), None)
            if current is not None:
                current["business"] = outcome
                save_accounts(accounts)
    finally:
        check_progress.update(is_running=False, stop_requested=False, current_account="")


@app.post("/api/accounts/check-business")
async def start_business(req: BatchCheckRequest, background_tasks: BackgroundTasks):
    if check_progress["is_running"]:
        return {"success": False, "message": "Đang chạy một lượt kiểm tra"}
    ids = None if req.account_ids is None else set(req.account_ids)
    targets = []
    for a in load_accounts():
        if ids is not None:
            if a["id"] not in ids:
                continue
        elif req.only_pending:
            biz_state = (a.get("business") or {}).get("status", "pending")
            if biz_state not in ("pending", "review"):
                continue
        targets.append({k: a[k] for k in ("id", "account", "password", "two_fa") if k in a})
    if not targets:
        return {"success": False, "message": "Chưa có tài khoản để kiểm tra Business"}
    check_progress.update(is_running=True, mode="business", total=len(targets), current_index=0,
                          stop_requested=False, current_account="")
    background_tasks.add_task(run_business_batch, targets, req.headless)
    return {"success": True, "message": f"Đang kiểm tra Business cho {len(targets)} tài khoản"}


@app.post("/api/accounts/stop-check")
async def stop_batch_check():
    global check_progress
    if check_progress["is_running"]:
        check_progress["stop_requested"] = True
        return {"success": True, "message": "Đang dừng tiến trình..."}
    return {"success": False, "message": "Không có tác vụ nào đang chạy"}

@app.post("/api/accounts/open-browser")
async def open_browser(req: SingleCheckRequest):
    accounts = load_accounts()
    target = next((a for a in accounts if a["id"] == req.account_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản")

    target["live_totp"] = get_totp_info(target.get("two_fa", ""))
    script_path = os.path.join(BASE_DIR, "launch_browser.py")
    
    subprocess.Popen(
        [sys.executable, script_path, json.dumps(target)],
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    )
    return {"success": True, "message": "Đã mở trình duyệt cho tài khoản"}


@app.post("/api/accounts/business-sign-in")
async def business_sign_in(req: SingleCheckRequest):
    if check_progress["is_running"]:
        return {"success": False, "message": "Hãy đợi lượt kiểm tra kết thúc trước khi mở hồ sơ"}
    if not any(a["id"] == req.account_id for a in load_accounts()):
        raise HTTPException(404, "Không tìm thấy tài khoản")
    if not os.path.isfile(EDGE_EXECUTABLE):
        raise HTTPException(503, "Không tìm thấy Microsoft Edge")
    profile = os.path.join(BASE_DIR, "profiles", f"profile_{req.account_id}")
    subprocess.Popen([sys.executable, os.path.join(BASE_DIR, "business_sign_in.py"), profile])
    return {"success": True, "message": "Đăng nhập đúng email rồi đóng cửa sổ Edge trước khi kiểm tra lại"}

@app.put("/api/accounts/{account_id}/status")
async def update_status(account_id: str, req: StatusUpdateRequest):
    accounts = load_accounts()
    target = next((a for a in accounts if a["id"] == account_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản")

    status_map = {
        "eligible": ("ĐẠT YÊU CẦU", "green"),
        "claimed": ("Đã nhận ưu đãi rồi (Loại)", "red"),
        "verified": ("Đã xác minh thành công", "blue"),
        "expired": ("Hết hạn / Lỗi", "gray"),
        "login_error": ("Lỗi đăng nhập / Sai mật khẩu", "orange"),
        "pending": ("Chưa kiểm tra", "gray")
    }

    target["status"] = req.status
    label, color = status_map.get(req.status, (req.status, "gray"))
    target["status_label"] = label
    target["badge_color"] = color
    if req.notes is not None:
        target["notes"] = req.notes
    target["last_checked"] = time.strftime("%Y-%m-%d %H:%M:%S")

    save_accounts(accounts)
    return {"success": True, "account": target}

@app.delete("/api/accounts/{account_id}")
async def delete_account(account_id: str):
    accounts = load_accounts()
    filtered = [a for a in accounts if a["id"] != account_id]
    save_accounts(filtered)
    return {"success": True, "deleted": account_id}

@app.delete("/api/accounts")
async def clear_accounts(filter_type: str = Query("all")):
    accounts = load_accounts()
    if filter_type == "all":
        if check_progress["is_running"]:
            raise HTTPException(409, "Hãy dừng lượt kiểm tra và chờ hoàn tất trước khi xóa danh sách.")
        save_accounts([])
        return {"success": True, "count": len(accounts)}
    elif filter_type == "claimed":
        kept = [a for a in accounts if a.get("status") != "claimed"]
        save_accounts(kept)
        return {"success": True, "deleted": len(accounts) - len(kept)}
    elif filter_type == "duplicates":
        seen = set()
        kept = []
        for a in accounts:
            email = a.get("account", "").lower()
            if email not in seen:
                seen.add(email)
                kept.append(a)
        save_accounts(kept)
        return {"success": True, "deleted": len(accounts) - len(kept)}
    return {"success": False, "message": "Bộ lọc không hợp lệ"}

@app.get("/api/export")
async def export_accounts(
    filter_status: str = Query("all"),
    format_type: str = Query("raw"),
    separator: str = Query("|")
):
    accounts = load_accounts()
    
    is_biz_export = filter_status.startswith("biz_")
    if is_biz_export:
        biz_target = filter_status[4:]
        accounts = [a for a in accounts if (a.get("business") or {}).get("status") == biz_target]
    elif filter_status != "all":
        accounts = [a for a in accounts if a.get("status") == filter_status]

    if format_type == "csv":
        lines = ["Tài khoản,Mật khẩu,2FA,Link đăng nhập,Trạng thái,Ghi chú"]
        for a in accounts:
            status_val = (a.get("business") or {}).get("label", "") if is_biz_export else a.get("status_label", "")
            notes_val = (a.get("business") or {}).get("details", "") if is_biz_export else a.get("notes", "")
            row = [
                f'"{a.get("account","")}"',
                f'"{a.get("password","")}"',
                f'"{a.get("two_fa","")}"',
                f'"{a.get("link","")}"',
                f'"{status_val}"',
                f'"{notes_val}"'
            ]
            lines.append(",".join(row))
        content = "\n".join(lines)
        return Response(
            content=content,
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=chatgpt_sheerid_{filter_status}.csv"}
        )
    elif format_type == "json":
        return JSONResponse(content=accounts)
    else:
        lines = []
        for a in accounts:
            parts = [
                a.get("account", ""),
                a.get("password", ""),
                a.get("two_fa", ""),
            ]
            if not is_biz_export or a.get("link"):
                parts.append(a.get("link", ""))
            if format_type == "raw_status":
                parts.append((a.get("business") or {}).get("label", "") if is_biz_export else a.get("status_label", ""))
            lines.append(separator.join(parts))
        content = "\n".join(lines)
        return PlainTextResponse(
            content=content,
            headers={"Content-Disposition": f"attachment; filename=chatgpt_sheerid_{filter_status}.txt"}
        )

if __name__ == "__main__":
    import uvicorn
    print("\n" + "="*60)
    print("  ChatGPT SheerID Student Filter & Manager")
    print("  Đang khởi chạy tại http://127.0.0.1:8000")
    print("="*60 + "\n")
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
