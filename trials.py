"""1회 체험 관리 코어 (사이드바 확장 기능).

화면(web/index.html)과 분리된 순수 파이썬 모듈이다. 검증·정렬·필터·상태 토글·
원자적 저장 규칙을 여기에 모아 unittest 로 전수 검증하고, app.py 의 JS 브리지와
dev_server.py 가 같은 규칙을 쓴다.

저장 위치: %APPDATA%/PilatesCalc/trials.json  (state.json 옆 전용 파일)
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import date, datetime

# ---------------------------------------------------------------------------
# 기준 값
# ---------------------------------------------------------------------------

KIND_PERSONAL = "personal"
KIND_GROUP = "group"
KINDS = (KIND_PERSONAL, KIND_GROUP)
KIND_LABEL = {KIND_PERSONAL: "개인", KIND_GROUP: "그룹"}

STATUS_PRE = "pre"
STATUS_REGISTERED = "registered"
STATUS_THINKING = "thinking"
STATUS_NONE = "none"
# 등록 뱃지를 한 번 누를 때마다 이 순서로 넘어간다.
STATUS_CYCLE = (STATUS_PRE, STATUS_REGISTERED, STATUS_THINKING, STATUS_NONE)
STATUSES = STATUS_CYCLE
STATUS_LABEL = {
    STATUS_PRE: "체험전",
    STATUS_REGISTERED: "등록완료",
    STATUS_THINKING: "고민중",
    STATUS_NONE: "미등록",
}

FILTER_ALL = "all"
FILTER_TODAY = "today"
FILTER_UNPAID = "unpaid"
FILTER_UNREGISTERED = "unregistered"
FILTER_STATUSES = (FILTER_ALL, FILTER_TODAY, FILTER_UNPAID, FILTER_UNREGISTERED)

NAME_MAX = 30
PHONE_MAX_LEN = 11
MEMO_MAX = 120
STAFF_MAX = 20

DATE_RE = re.compile(r"^(\d{4})[-./](\d{1,2})[-./](\d{1,2})$")
DATE_DIGITS_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")

DATA_DIR_NAME = "PilatesCalc"
DATA_FILE_NAME = "trials.json"


class TrialError(ValueError):
    """입력값이 규칙에 맞지 않을 때. 화면에는 이 메시지를 그대로 보여 준다."""


# ---------------------------------------------------------------------------
# 값 정규화
# ---------------------------------------------------------------------------


def data_dir() -> str:
    """%APPDATA%/PilatesCalc (윈도우) 또는 ~/.config/PilatesCalc."""
    base = os.getenv("APPDATA") or os.path.expanduser("~/.config")
    path = os.path.join(base, DATA_DIR_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def default_path() -> str:
    return os.path.join(data_dir(), DATA_FILE_NAME)


def digits_only(text) -> str:
    return re.sub(r"\D", "", str(text or ""))


def format_phone(text) -> str:
    """숫자만 받아 010-1234-5678 / 010-123-4567 로 보여 준다."""
    digits = digits_only(text)
    if len(digits) == 11:
        return f"{digits[:3]}-{digits[3:7]}-{digits[7:]}"
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return digits


def normalize_phone(text) -> str:
    """저장용 전화번호(숫자만). 비어 있으면 빈 문자열."""
    digits = digits_only(text)
    if not digits:
        return ""
    # 010-1234-5678(11자리) · 010-123-4567(10자리)만 받는다.
    if len(digits) not in (10, 11):
        raise TrialError("휴대폰번호를 확인해 주세요.")
    if not digits.startswith("0"):
        raise TrialError("휴대폰번호를 확인해 주세요.")
    return digits


def normalize_date(text) -> str:
    """YYYY-MM-DD 로 맞춘다. '2026.12.07' · '2026/12/07' · '20261207' 도 받는다."""
    raw = str(text or "").strip()
    if not raw:
        raise TrialError("체험 날짜를 선택해 주세요.")
    match = DATE_RE.match(raw) or DATE_DIGITS_RE.match(raw)
    if not match:
        raise TrialError("체험 날짜를 확인해 주세요.")
    year, month, day = (int(part) for part in match.groups())
    try:
        return date(year, month, day).isoformat()
    except ValueError as exc:
        raise TrialError("체험 날짜를 확인해 주세요.") from exc


def normalize_time(text) -> str:
    """HH:MM 으로 맞춘다. '15:00' · '9:5' · '1500' · '930' 을 모두 받는다."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    paired = re.match(r"^(\d{1,2})\s*[:.시]\s*(\d{1,2})?\s*분?$", raw)
    if paired:
        hour = int(paired.group(1))
        minute = int(paired.group(2) or 0)
    else:
        digits = digits_only(raw)
        if not digits:
            raise TrialError("시간을 확인해 주세요.")
        if len(digits) <= 2:
            hour, minute = int(digits), 0
        elif len(digits) in (3, 4):
            hour, minute = int(digits[:-2]), int(digits[-2:])
        else:
            raise TrialError("시간을 확인해 주세요.")
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise TrialError("시간을 확인해 주세요.")
    return f"{hour:02d}:{minute:02d}"


def today_iso(today=None) -> str:
    if today is None:
        return date.today().isoformat()
    if isinstance(today, datetime):
        return today.date().isoformat()
    if isinstance(today, date):
        return today.isoformat()
    return normalize_date(today)


def _short_text(value, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


# ---------------------------------------------------------------------------
# 한 건 검증
# ---------------------------------------------------------------------------


def clean_trial(payload: dict) -> dict:
    """입력 폼 값을 저장할 수 있는 형태로 검증·정규화한다(id·created_at 제외)."""
    if not isinstance(payload, dict):
        raise TrialError("저장할 내용이 없습니다.")

    kind = str(payload.get("kind") or KIND_PERSONAL)
    if kind not in KINDS:
        raise TrialError("구분을 선택해 주세요.")

    name = _short_text(payload.get("name"), NAME_MAX)
    if not name:
        raise TrialError("이름을 입력해 주세요.")

    when = normalize_date(payload.get("date"))
    at = normalize_time(payload.get("time"))

    status = str(payload.get("status") or STATUS_PRE)
    if status not in STATUSES:
        status = STATUS_PRE

    instructor = _short_text(payload.get("instructor"), STAFF_MAX)
    if kind == KIND_GROUP:
        # 그룹레슨은 담당 강사가 따로 없다(칸이 비활성화된다).
        instructor = ""

    return {
        "kind": kind,
        "instructor": instructor,
        "manager": _short_text(payload.get("manager"), STAFF_MAX),
        "date": when,
        "time": at,
        "name": name,
        "phone": normalize_phone(payload.get("phone")),
        "memo": _short_text(payload.get("memo"), MEMO_MAX),
        "paid": bool(payload.get("paid")),
        "status": status,
    }


# ---------------------------------------------------------------------------
# 정렬·필터
# ---------------------------------------------------------------------------


def _sort_key(trial: dict):
    """위가 최신, 아래가 오래된 순 — 체험일시 내림차순."""
    when = str(trial.get("date") or "")
    at = str(trial.get("time") or "") or "00:00"
    created = str(trial.get("created_at") or "")
    return (when, at, created)


def sort_trials(items) -> list:
    return sorted((t for t in items if isinstance(t, dict)), key=_sort_key, reverse=True)


def matches_query(trial: dict, query: str) -> bool:
    text = str(query or "").strip().lower()
    if not text:
        return True
    if text in str(trial.get("name") or "").lower():
        return True
    digits = digits_only(text)
    if digits and digits in digits_only(trial.get("phone")):
        return True
    return False


def _passes_kinds(trial: dict, kinds) -> bool:
    wanted = [k for k in (kinds or []) if k in KINDS]
    if not wanted:
        return True
    return trial.get("kind") in wanted


def filter_trials(
    items,
    kinds=None,
    status: str = FILTER_ALL,
    query: str = "",
    today=None,
) -> list:
    """구분(개인·그룹) · 상태 · 검색어를 함께 적용한 목록. 정렬은 하지 않는다."""
    day = today_iso(today)
    status = status if status in FILTER_STATUSES else FILTER_ALL
    out = []
    for trial in items or []:
        if not isinstance(trial, dict):
            continue
        if not _passes_kinds(trial, kinds):
            continue
        if not matches_query(trial, query):
            continue
        if status == FILTER_TODAY and trial.get("date") != day:
            continue
        if status == FILTER_UNPAID and bool(trial.get("paid")):
            continue
        if status == FILTER_UNREGISTERED and trial.get("status") != STATUS_NONE:
            continue
        out.append(trial)
    return out


def today_count(items, kinds=None, query: str = "", today=None) -> int:
    """`오늘예정 {N}` — 구분·검색만 적용한 오늘 체험 수."""
    day = today_iso(today)
    count = 0
    for trial in items or []:
        if not isinstance(trial, dict):
            continue
        if not _passes_kinds(trial, kinds):
            continue
        if not matches_query(trial, query):
            continue
        if trial.get("date") == day:
            count += 1
    return count


def next_status(current: str) -> str:
    """등록 뱃지 순환: 체험전 → 등록완료 → 고민중 → 미등록 → 체험전."""
    try:
        index = STATUS_CYCLE.index(current)
    except ValueError:
        return STATUS_CYCLE[0]
    return STATUS_CYCLE[(index + 1) % len(STATUS_CYCLE)]


# ---------------------------------------------------------------------------
# 저장소
# ---------------------------------------------------------------------------


def _normalize_record(record: dict) -> dict:
    """파일에 남아 있던 예전/깨진 값을 화면이 견디는 형태로 맞춘다."""
    kind = record.get("kind") if record.get("kind") in KINDS else KIND_PERSONAL
    status = record.get("status") if record.get("status") in STATUSES else STATUS_PRE
    return {
        "id": str(record.get("id") or uuid.uuid4().hex),
        "kind": kind,
        "instructor": _short_text(record.get("instructor"), STAFF_MAX),
        "manager": _short_text(record.get("manager"), STAFF_MAX),
        "date": str(record.get("date") or ""),
        "time": str(record.get("time") or ""),
        "name": _short_text(record.get("name"), NAME_MAX),
        "phone": digits_only(record.get("phone"))[:PHONE_MAX_LEN],
        "memo": _short_text(record.get("memo"), MEMO_MAX),
        "paid": bool(record.get("paid")),
        "status": status,
        "created_at": str(record.get("created_at") or ""),
        "updated_at": str(record.get("updated_at") or ""),
    }


class TrialStore:
    """trials.json 읽기·쓰기. 저장은 임시 파일 → os.replace 로 원자적으로 한다."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path or default_path()

    # 읽기 ---------------------------------------------------------------
    def load(self) -> list:
        try:
            with open(self.path, encoding="utf-8") as fp:
                data = json.load(fp)
        except FileNotFoundError:
            return []
        except Exception:
            self._keep_corrupt_copy()
            return []

        if isinstance(data, dict):
            records = data.get("trials")
        else:
            records = data
        if not isinstance(records, list):
            return []
        items = [_normalize_record(r) for r in records if isinstance(r, dict)]
        return sort_trials(items)

    def _keep_corrupt_copy(self) -> None:
        """읽지 못한 파일은 덮어쓰기 전에 옆에 남겨 둔다(데이터 복구 여지)."""
        try:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            os.replace(self.path, f"{self.path}.corrupt-{stamp}")
        except OSError:
            pass

    # 쓰기 ---------------------------------------------------------------
    def save(self, items) -> list:
        records = sort_trials([_normalize_record(t) for t in items if isinstance(t, dict)])
        payload = {"version": 1, "trials": records}
        directory = os.path.dirname(self.path) or "."
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            pass
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        return records

    # 조작 ---------------------------------------------------------------
    def get(self, trial_id: str):
        for trial in self.load():
            if trial.get("id") == trial_id:
                return trial
        return None

    def upsert(self, payload: dict) -> dict:
        """id 가 있으면 그 건을 고치고, 없으면 새로 만든다."""
        if not isinstance(payload, dict):
            raise TrialError("저장할 내용이 없습니다.")
        trial_id = str(payload.get("id") or "").strip()
        clean = clean_trial(payload)
        items = self.load()
        now = datetime.now().isoformat(timespec="seconds")

        if trial_id:
            for index, trial in enumerate(items):
                if trial.get("id") == trial_id:
                    clean.update(
                        {
                            "id": trial_id,
                            "created_at": trial.get("created_at") or now,
                            "updated_at": now,
                        }
                    )
                    items[index] = clean
                    self.save(items)
                    return clean
            raise TrialError("수정할 체험 기록을 찾지 못했습니다.")

        clean.update({"id": uuid.uuid4().hex, "created_at": now, "updated_at": now})
        items.append(clean)
        self.save(items)
        return clean

    def remove(self, trial_id: str) -> bool:
        items = self.load()
        remain = [t for t in items if t.get("id") != trial_id]
        if len(remain) == len(items):
            return False
        self.save(remain)
        return True

    def toggle(self, trial_id: str, field: str) -> dict:
        """입금(미입금↔완료) · 등록(체험전→등록완료→고민중→미등록) 뱃지 원클릭 변경."""
        if field not in ("paid", "status"):
            raise TrialError("바꿀 수 없는 항목입니다.")
        items = self.load()
        for index, trial in enumerate(items):
            if trial.get("id") != trial_id:
                continue
            if field == "paid":
                trial["paid"] = not bool(trial.get("paid"))
            else:
                trial["status"] = next_status(trial.get("status"))
            trial["updated_at"] = datetime.now().isoformat(timespec="seconds")
            items[index] = trial
            self.save(items)
            return trial
        raise TrialError("체험 기록을 찾지 못했습니다.")


# ---------------------------------------------------------------------------
# 화면 응답용
# ---------------------------------------------------------------------------


def view(trial: dict) -> dict:
    """화면이 그대로 쓸 수 있게 전화번호 표시 형식까지 붙여 돌려준다."""
    out = dict(trial)
    out["phone_text"] = format_phone(trial.get("phone"))
    out["kind_label"] = KIND_LABEL.get(trial.get("kind"), "")
    out["status_label"] = STATUS_LABEL.get(trial.get("status"), "")
    return out


def view_list(items) -> list:
    return [view(t) for t in sort_trials(items)]


def summarize(items, today=None) -> dict:
    """`오늘예정 {N}` 등 화면 카운터."""
    day = today_iso(today)
    items = [t for t in items or [] if isinstance(t, dict)]
    return {
        "total": len(items),
        "today": sum(1 for t in items if t.get("date") == day),
        "unpaid": sum(1 for t in items if not t.get("paid")),
        "unregistered": sum(1 for t in items if t.get("status") == STATUS_NONE),
    }
