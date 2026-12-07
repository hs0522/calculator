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
from datetime import date, datetime, time as clock_time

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
STATUS_CANCELLED = "cancelled"
# 등록 뱃지를 한 번 누를 때마다 이 순서로 넘어간다.
STATUS_CYCLE = (STATUS_PRE, STATUS_REGISTERED, STATUS_THINKING, STATUS_NONE, STATUS_CANCELLED)
# 이미 지난 체험은 다시 `체험전`으로 돌아가지 않고 이 순서로만 넘어간다.
STATUS_PAST_CYCLE = (STATUS_REGISTERED, STATUS_THINKING, STATUS_NONE, STATUS_CANCELLED)
STATUSES = STATUS_CYCLE
STATUS_LABEL = {
    STATUS_PRE: "체험전",
    STATUS_REGISTERED: "등록완료",
    STATUS_THINKING: "고민중",
    STATUS_NONE: "미등록",
    STATUS_CANCELLED: "취소",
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


def _coerce_now(now=None) -> datetime:
    """`now` 를 datetime 으로 맞춘다. 문자열(ISO)·date·None 을 모두 받는다."""
    if now is None:
        return datetime.now()
    if isinstance(now, datetime):
        return now
    if isinstance(now, date):
        return datetime.combine(now, clock_time.min)
    text = str(now).strip()
    if not text:
        return datetime.now()
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    try:
        return datetime.combine(normalize_date(text), clock_time.min)
    except TrialError:
        return datetime.now()


def trial_datetime(trial: dict):
    """체험일시(date + time)를 datetime 으로. 날짜가 없거나 깨졌으면 None."""
    if not isinstance(trial, dict):
        return None
    raw_day = str(trial.get("date") or "").strip()
    if not raw_day:
        return None
    try:
        day = date.fromisoformat(raw_day)
    except ValueError:
        try:
            day = date.fromisoformat(normalize_date(raw_day))
        except TrialError:
            return None
    raw_at = str(trial.get("time") or "").strip() or "00:00"
    try:
        at = clock_time.fromisoformat(raw_at)
    except ValueError:
        at = clock_time.min
    return datetime.combine(day, at)


def is_past(trial: dict, now=None) -> bool:
    """체험일시가 지금보다 앞섰는지. 날짜를 읽을 수 없으면 False(지난 것으로 보지 않는다)."""
    when = trial_datetime(trial)
    if when is None:
        return False
    return when < _coerce_now(now)


def effective_status(trial: dict, now=None) -> str:
    """화면에 보여 줄 상태.

    저장된 상태가 `체험전` 인데 체험일시가 이미 지났으면 `미등록` 으로 본다(그 날이 지나도
    등록하지 않은 건이므로). 사용자가 직접 고른 등록완료·고민중·미등록·취소는 그대로 둔다.
    저장 파일의 status 는 건드리지 않는다 — 날짜를 다시 미래로 고치면 `체험전` 으로 돌아온다.
    """
    status = str((trial or {}).get("status") or "")
    if status not in STATUSES:
        status = STATUS_PRE
    if status == STATUS_PRE and is_past(trial, now):
        return STATUS_NONE
    return status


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
    now=None,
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
        # 취소한 건은 입금 여부와 상관없이 미입금 목록에서 뺀다(실제로 받을 돈만 본다).
        if status == FILTER_UNPAID and (
            bool(trial.get("paid")) or effective_status(trial, now) == STATUS_CANCELLED
        ):
            continue
        if status == FILTER_UNREGISTERED and effective_status(trial, now) != STATUS_NONE:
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


def next_status(current: str, past: bool = False) -> str:
    """등록 뱃지 순환.

    미래: 체험전 → 등록완료 → 고민중 → 미등록 → 취소 → 체험전
    지난 체험(past=True): 등록완료 → 고민중 → 미등록 → 취소 → 등록완료 (체험전은 건너뛴다)
    """
    cycle = STATUS_PAST_CYCLE if past else STATUS_CYCLE
    try:
        index = cycle.index(current)
    except ValueError:
        return cycle[0]
    return cycle[(index + 1) % len(cycle)]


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

    def import_many(self, records) -> dict:
        """브라우저 localStorage 에 남은 기록을 옮겨 온다(v1.1.7).

        앱이 브리지를 붙이지 못한 짧은 사이 화면이 localStorage 에 저장한 기록을
        trials.json 으로 합친다. trials.json 이 우선이고, 이미 있는 건은 건드리지 않는다.
        - 같은 id 가 이미 있으면 건너뛴다.
        - 이름·날짜·시간이 같은 기록이 있으면 같은 건으로 보고 건너뛴다(두 번 옮겨도 늘지 않는다).
        - 깨진 기록은 건너뛰고 나머지는 저장한다.
        돌려주는 값: {"moved": 옮긴 수, "skipped": 건너뛴 수}
        """
        if records is None:
            records = []
        if not isinstance(records, (list, tuple)):
            raise TrialError("옮길 기록을 읽지 못했습니다.")

        items = self.load()
        ids = {str(t.get("id") or "") for t in items}
        stamps = {
            (str(t.get("name") or ""), str(t.get("date") or ""), str(t.get("time") or ""))
            for t in items
        }
        now = datetime.now().isoformat(timespec="seconds")
        moved = 0
        skipped = 0
        for record in records:
            if not isinstance(record, dict):
                skipped += 1
                continue
            try:
                clean = clean_trial(record)
            except TrialError:
                skipped += 1
                continue
            stamp = (clean["name"], clean["date"], clean["time"])
            trial_id = str(record.get("id") or "").strip()
            if (trial_id and trial_id in ids) or stamp in stamps:
                skipped += 1
                continue
            clean.update(
                {
                    "id": trial_id or uuid.uuid4().hex,
                    "created_at": str(record.get("created_at") or "") or now,
                    "updated_at": now,
                }
            )
            ids.add(clean["id"])
            stamps.add(stamp)
            items.append(clean)
            moved += 1
        if moved:
            self.save(items)
        return {"moved": moved, "skipped": skipped}

    def toggle(self, trial_id: str, field: str, now=None) -> dict:
        """입금(미입금↔완료) · 등록 뱃지 원클릭 변경.

        지난 체험은 `체험전`을 건너뛰고 순환하며, 취소한 건은 입금을 바꾸지 않는다
        (입금 칸도 `취소`로 보이므로 실수로 완료·미입금이 되지 않게 막는다).
        """
        if field not in ("paid", "status"):
            raise TrialError("바꿀 수 없는 항목입니다.")
        items = self.load()
        now = _coerce_now(now)
        for index, trial in enumerate(items):
            if trial.get("id") != trial_id:
                continue
            if field == "paid":
                if effective_status(trial, now) == STATUS_CANCELLED:
                    raise TrialError("등록여부가 취소인 건은 입금을 바꿀 수 없습니다.")
                trial["paid"] = not bool(trial.get("paid"))
            else:
                trial["status"] = next_status(
                    effective_status(trial, now), past=is_past(trial, now)
                )
            trial["updated_at"] = now.isoformat(timespec="seconds")
            items[index] = trial
            self.save(items)
            return trial
        raise TrialError("체험 기록을 찾지 못했습니다.")


# ---------------------------------------------------------------------------
# 화면 응답용
# ---------------------------------------------------------------------------


def view(trial: dict, now=None) -> dict:
    """화면이 그대로 쓸 수 있게 전화번호 표시 형식까지 붙여 돌려준다.

    `status` 는 저장된 값 그대로 두고(수정 화면이 그 값을 다시 저장한다),
    번지는 `effective_status`(지난 체험전 → 미등록)를 쓴다.
    """
    out = dict(trial)
    status = effective_status(trial, now)
    out["phone_text"] = format_phone(trial.get("phone"))
    out["kind_label"] = KIND_LABEL.get(trial.get("kind"), "")
    out["effective_status"] = status
    out["status_label"] = STATUS_LABEL.get(status, "")
    return out


def view_list(items, now=None) -> list:
    return [view(t, now) for t in sort_trials(items)]


def summarize(items, today=None, now=None) -> dict:
    """`오늘예정 {N}` 등 화면 카운터. 입금·미등록은 화면에 보이는 상태 기준이다."""
    day = today_iso(today)
    items = [t for t in items or [] if isinstance(t, dict)]
    return {
        "total": len(items),
        "today": sum(1 for t in items if t.get("date") == day),
        "unpaid": sum(
            1
            for t in items
            if not t.get("paid") and effective_status(t, now) != STATUS_CANCELLED
        ),
        "unregistered": sum(1 for t in items if effective_status(t, now) == STATUS_NONE),
        "cancelled": sum(1 for t in items if effective_status(t, now) == STATUS_CANCELLED),
    }
