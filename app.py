from fastapi import FastAPI, Query
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
import datetime as dt
from dotenv import load_dotenv

from obus_core import (
    load_env, ensure_session, post_with_session, ztime
)

app = FastAPI(title="OBUS Bridge API", version="1.1.1")

@app.on_event("startup")
def _startup():
    load_dotenv()

class TicketRange(BaseModel):
    start: str
    end: str
    creation_time: int = 1

class SalesRefundsBody(BaseModel):
    startDate: str
    endDate: str
    creation_time: Optional[int] = 1

class SalesRefundsByUsersBody(BaseModel):
    startDate: str = Field(...)
    endDate: str = Field(...)
    creation_time: Optional[int] = Field(1)
    userIds: List[int] = Field(...)
    branchId: Optional[int] = Field(None)

def _summarize_obus_items(raw_response: Dict[str, Any]) -> Dict[str, Any]:
    summary = {"totalSales": 0.0, "totalRefunds": 0.0, "netRevenue": 0.0}
    data = (raw_response or {}).get("response", {}).get("data")

    if not isinstance(data, list):
        return {"summary": None}

    def _as_float(x):
        try:
            return float(x)
        except Exception:
            return 0.0

    any_flag = False
    for item in data:
        amount = (
            item.get("amount")
            or item.get("total-amount")
            or item.get("total-price")
            or item.get("price")
            or item.get("fare")
            or 0
        )
        val = _as_float(amount)

        is_refund = False
        if isinstance(item.get("is-refund"), bool):
            is_refund = item["is-refund"]
        elif str(item.get("is-refund")).lower() in ("1", "true"):
            is_refund = True
        elif str(item.get("refund")).lower() in ("1", "true"):
            is_refund = True
        elif str(item.get("action", "")).lower() in ("refund", "cancel", "iade", "iptal"):
            is_refund = True
        elif str(item.get("type", "")).lower() in ("refund", "iade"):
            is_refund = True

        if val != 0:
            any_flag = True
            if is_refund:
                summary["totalRefunds"] += abs(val)
            else:
                summary["totalSales"] += abs(val)

    if any_flag:
        summary["netRevenue"] = summary["totalSales"] - summary["totalRefunds"]
        return {"summary": summary}
    else:
        return {"summary": None}

@app.get("/", include_in_schema=False)
def root_info():
    return {
        "ok": True,
        "message": "OBUS Bridge API aktif",
        "version": "1.1.1",
        "endpoints": [
            "/getsession",
            "/getSalesAndRefunds",
            "/getSalesAndRefundsByUsers",
            "/healthz"
        ]
    }

@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True, "service": "obus-bridge", "status": "up"}

@app.post("/getsession")
def getsession():
    cfg = load_env()
    sess = ensure_session(cfg)
    return {"ok": True, "session": {"session-id": sess["session-id"], "device-id": sess["device-id"]}}

@app.post("/getSalesAndRefunds")
def get_sales_and_refunds(body: SalesRefundsBody):
    cfg = load_env()
    d0 = dt.date.fromisoformat(body.startDate)
    d1 = dt.date.fromisoformat(body.endDate)
    ct = int(body.creation_time or 1)

    data_obj = {
        "start-date": ztime(d0, True),
        "end-date": ztime(d1, False),
        "is-order-creation-time": 1 if ct == 1 else 0
    }
    status, j = post_with_session(cfg, "/web/getjourneyticketlist", data_obj, token=cfg["TOKEN"], retry_alt_auth=True)
    agg = _summarize_obus_items({"response": j})
    return {"status": status, "summary": agg.get("summary")}

@app.post("/getSalesAndRefundsByUsers")
def get_sales_and_refunds_by_users(payload: SalesRefundsByUsersBody):
    cfg = load_env()
    d0 = dt.date.fromisoformat(payload.startDate)
    d1 = dt.date.fromisoformat(payload.endDate)
    branch_id = payload.branchId if payload.branchId is not None else (int(os.getenv("BRANCH_ID")) if os.getenv("BRANCH_ID") else None)
    ct = int(payload.creation_time or 1)

    results = []
    for uid in payload.userIds:
        data_obj = {
            "start-date": ztime(d0, True),
            "end-date": ztime(d1, False),
            "is-order-creation-time": 1 if ct == 1 else 0,
            "user-id": int(uid)
        }
        if branch_id is not None:
            data_obj["branch-id"] = int(branch_id)

        status, j = post_with_session(cfg, "/web/getjourneyticketlist", data_obj, token=cfg["TOKEN"], retry_alt_auth=True)
        agg = _summarize_obus_items({"response": j})
        results.append({
            "userId": uid,
            "status": status,
            "summary": agg.get("summary")
        })

    team_summary = None
    s_total = r_total = 0.0
    any_sum = False
    for r in results:
        if r.get("summary"):
            any_sum = True
            s_total += float(r["summary"].get("totalSales", 0.0))
            r_total += float(r["summary"].get("totalRefunds", 0.0))
    if any_sum:
        team_summary = {
            "totalSales": round(s_total, 2),
            "totalRefunds": round(r_total, 2),
            "netRevenue": round(s_total - r_total, 2)
        }

    return {
        "ok": True,
        "range": {
            "startDate": payload.startDate,
            "endDate": payload.endDate,
            "creation_time": ct,
            "branchId": branch_id
        },
        "results": results,
        "teamSummary": team_summary
    }
