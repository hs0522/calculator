"""1회 체험 관리(trials.py) 단위 테스트 (python -m unittest · pytest 공용).

검증·정규화, 정렬(위가 최신), 필터(구분·오늘·미입금·미등록), 검색(이름·전화번호),
상태 토글 순환, 원자적 저장(trials.json)까지 화면과 무관한 규칙을 고정한다.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import trials  # noqa: E402


def sample(**over):
    base = {
        "kind": "personal",
        "instructor": "김태희",
        "manager": "박실장",
        "date": "2026-12-07",
        "time": "11:00",
        "name": "정하은",
        "phone": "010-7740-1290",
        "memo": "산후 회복 레슨 문의",
    }
    base.update(over)
    return base


class TrialStoreCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "trials.json")
        self.store = trials.TrialStore(self.path)

    def tearDown(self):
        self._tmp.cleanup()

    def add(self, **over):
        return self.store.upsert(sample(**over))


class TestValues(unittest.TestCase):
    def test_phone_format(self):
        self.assertEqual(trials.format_phone("01077401290"), "010-7740-1290")
        self.assertEqual(trials.format_phone("010-7740-1290"), "010-7740-1290")
        self.assertEqual(trials.format_phone("0101234567"), "010-123-4567")
        self.assertEqual(trials.format_phone(""), "")
        self.assertEqual(trials.digits_only("010-7740-1290"), "01077401290")

    def test_phone_validation(self):
        self.assertEqual(trials.normalize_phone("010-7740-1290"), "01077401290")
        self.assertEqual(trials.normalize_phone(""), "")
        for bad in ("0101234", "010123456789", "27401290"):
            with self.assertRaises(trials.TrialError):
                trials.normalize_phone(bad)

    def test_date_normalization(self):
        self.assertEqual(trials.normalize_date("2026-12-07"), "2026-12-07")
        self.assertEqual(trials.normalize_date("2026.12.7"), "2026-12-07")
        self.assertEqual(trials.normalize_date("2026/12/07"), "2026-12-07")
        self.assertEqual(trials.normalize_date("20261207"), "2026-12-07")
        for bad in ("", "2026-13-01", "12/07/2026", "내일"):
            with self.assertRaises(trials.TrialError):
                trials.normalize_date(bad)

    def test_time_normalization(self):
        self.assertEqual(trials.normalize_time("15:00"), "15:00")
        self.assertEqual(trials.normalize_time("1500"), "15:00")
        self.assertEqual(trials.normalize_time("9:5"), "09:05")
        self.assertEqual(trials.normalize_time("930"), "09:30")
        self.assertEqual(trials.normalize_time("0"), "00:00")
        self.assertEqual(trials.normalize_time(""), "")
        for bad in ("25:00", "12:75", "123456"):
            with self.assertRaises(trials.TrialError):
                trials.normalize_time(bad)

    def test_status_cycle(self):
        self.assertEqual(trials.next_status("pre"), "registered")
        self.assertEqual(trials.next_status("registered"), "thinking")
        self.assertEqual(trials.next_status("thinking"), "none")
        self.assertEqual(trials.next_status("none"), "cancelled")
        self.assertEqual(trials.next_status("cancelled"), "pre")
        self.assertEqual(trials.next_status("???"), "pre")
        # 지난 체험은 `체험전`을 건너뛴다(등록완료 → 고민중 → 미등록 → 취소 → 등록완료).
        self.assertEqual(trials.next_status("none", past=True), "cancelled")
        self.assertEqual(trials.next_status("cancelled", past=True), "registered")
        self.assertEqual(trials.next_status("pre", past=True), "registered")
        self.assertEqual(trials.next_status("???", past=True), "registered")


class TestCleanTrial(unittest.TestCase):
    def test_cancelled_status_is_allowed(self):
        self.assertEqual(trials.clean_trial(sample(status="cancelled"))["status"], "cancelled")
        self.assertEqual(trials.STATUS_LABEL[trials.clean_trial(sample(status="cancelled"))["status"]], "취소")

    def test_name_required(self):
        with self.assertRaises(trials.TrialError) as ctx:
            trials.clean_trial(sample(name="   "))
        self.assertIn("이름", str(ctx.exception))

    def test_kind_default_and_validation(self):
        self.assertEqual(trials.clean_trial(sample(kind=""))["kind"], "personal")
        with self.assertRaises(trials.TrialError):
            trials.clean_trial(sample(kind="vip"))

    def test_group_clears_instructor(self):
        # 그룹레슨은 담당 강사 칸이 비활성화되므로 저장할 때도 비운다.
        self.assertEqual(trials.clean_trial(sample(kind="group"))["instructor"], "")

    def test_unknown_status_falls_back(self):
        self.assertEqual(trials.clean_trial(sample(status="???"))["status"], "pre")

    def test_text_is_trimmed_and_capped(self):
        out = trials.clean_trial(sample(name="  정 하 은  ", memo="가" * 300))
        self.assertEqual(out["name"], "정 하 은")
        self.assertEqual(len(out["memo"]), trials.MEMO_MAX)


class TestStore(TrialStoreCase):
    def test_add_assigns_id_and_created_at(self):
        item = self.add()
        self.assertTrue(item["id"])
        self.assertTrue(item["created_at"])
        self.assertEqual(self.store.load()[0]["name"], "정하은")

    def test_save_is_atomic_and_leaves_no_tmp(self):
        self.add()
        self.assertTrue(os.path.exists(self.path))
        self.assertFalse(os.path.exists(self.path + ".tmp"))
        with open(self.path, encoding="utf-8") as fp:
            data = json.load(fp)
        self.assertEqual(data["version"], 1)
        self.assertEqual(len(data["trials"]), 1)

    def test_update_keeps_id_and_created_at(self):
        item = self.add()
        changed = self.store.upsert(dict(sample(name="정하은(변경)"), id=item["id"]))
        self.assertEqual(changed["id"], item["id"])
        self.assertEqual(changed["created_at"], item["created_at"])
        self.assertEqual(self.store.load()[0]["name"], "정하은(변경)")
        self.assertEqual(len(self.store.load()), 1)

    def test_update_unknown_id_raises(self):
        with self.assertRaises(trials.TrialError):
            self.store.upsert(dict(sample(), id="없는ID"))

    def test_remove(self):
        a = self.add(name="가")
        b = self.add(name="나", date="2026-12-08")
        self.assertTrue(self.store.remove(a["id"]))
        names = [t["name"] for t in self.store.load()]
        self.assertEqual(names, ["나"])
        self.assertFalse(self.store.remove("없는ID"))

    # v1.1.7: 브리지가 늦게 붙기 전 localStorage 에 남은 기록을 합친다 ----------
    def test_import_many_adds_missing_records(self):
        self.add(name="정하은")
        result = self.store.import_many(
            [
                {"id": "tlocal", "name": "임시기록", "date": "2026-12-08", "time": "11:00",
                 "phone": "010-1111-2222", "created_at": "2026-12-07T10:00:00"},
                # 이미 있는 건(이름·날짜·시간이 같다)은 늘지 않는다.
                {"name": "정하은", "date": "2026-12-07", "time": "11:00"},
                {"name": "", "date": "2026-12-08"},          # 깨진 기록
            ]
        )
        self.assertEqual(result, {"moved": 1, "skipped": 2})
        names = sorted(t["name"] for t in self.store.load())
        self.assertEqual(names, ["임시기록", "정하은"])
        imported = [t for t in self.store.load() if t["name"] == "임시기록"][0]
        self.assertEqual(imported["phone"], "01011112222")
        self.assertEqual(imported["created_at"], "2026-12-07T10:00:00")

    def test_import_many_twice_is_idempotent(self):
        records = [{"name": "박민서", "date": "2026-12-09", "time": "19:00"}]
        self.assertEqual(self.store.import_many(records), {"moved": 1, "skipped": 0})
        self.assertEqual(self.store.import_many(records), {"moved": 0, "skipped": 1})
        self.assertEqual(len(self.store.load()), 1)

    def test_import_many_rejects_non_list(self):
        with self.assertRaises(trials.TrialError):
            self.store.import_many("nonsense")

    def test_toggle_paid_and_status(self):
        item = self.add(date="2099-12-07")
        self.assertTrue(self.store.toggle(item["id"], "paid")["paid"])
        self.assertFalse(self.store.toggle(item["id"], "paid")["paid"])
        self.assertEqual(self.store.toggle(item["id"], "status")["status"], "registered")
        with self.assertRaises(trials.TrialError):
            self.store.toggle(item["id"], "name")

    def test_toggle_unknown_id_raises(self):
        with self.assertRaises(trials.TrialError):
            self.store.toggle("없는ID", "paid")

    def test_corrupt_file_is_kept_and_ignored(self):
        with open(self.path, "w", encoding="utf-8") as fp:
            fp.write("{ 깨진 json")
        self.assertEqual(self.store.load(), [])
        backups = [n for n in os.listdir(self._tmp.name) if ".corrupt-" in n]
        self.assertEqual(len(backups), 1)

    def test_missing_file_is_empty(self):
        self.assertEqual(self.store.load(), [])

    def test_migrates_unknown_fields_safely(self):
        with open(self.path, "w", encoding="utf-8") as fp:
            json.dump({"trials": [{"name": "옛기록", "kind": "???", "status": "???", "date": "2026-12-01"}]}, fp)
        item = self.store.load()[0]
        self.assertEqual(item["kind"], "personal")
        self.assertEqual(item["status"], "pre")
        self.assertTrue(item["id"])


class TestSortAndFilter(TrialStoreCase):
    def seed(self):
        self.add(name="정하은", date="2026-12-08", time="11:00")
        self.add(name="박민서", date="2026-12-07", time="19:00", kind="group", phone="01091824401")
        self.add(name="김지영", date="2026-12-07", time="14:00", phone="01034218812")
        self.add(name="오지훈", date="2026-12-04", time="20:00", kind="group", phone="01048901123")
        return self.store.load()

    def test_sorted_newest_first(self):
        items = self.seed()
        self.assertEqual([t["name"] for t in items], ["정하은", "박민서", "김지영", "오지훈"])

    def test_same_day_orders_by_time_desc(self):
        items = self.seed()
        same_day = [t["name"] for t in items if t["date"] == "2026-12-07"]
        self.assertEqual(same_day, ["박민서", "김지영"])

    def test_filter_kind(self):
        items = self.seed()
        groups = trials.filter_trials(items, kinds=["group"])
        self.assertEqual([t["name"] for t in groups], ["박민서", "오지훈"])
        both = trials.filter_trials(items, kinds=["group", "personal"])
        self.assertEqual(len(both), 4)
        self.assertEqual(len(trials.filter_trials(items, kinds=[])), 4)

    def test_filter_today(self):
        items = self.seed()
        today = trials.filter_trials(items, status=trials.FILTER_TODAY, today="2026-12-07")
        self.assertEqual([t["name"] for t in today], ["박민서", "김지영"])
        self.assertEqual(trials.today_count(items, today="2026-12-07"), 2)

    def test_filter_unpaid_and_unregistered(self):
        # 체험일시가 지나지 않은 시점을 기준으로 본다.
        before = "2026-12-01T09:00:00"
        self.seed()
        first = self.store.load()[0]
        self.store.toggle(first["id"], "paid")
        third = [t for t in self.store.load() if t["name"] == "김지영"][0]
        self.store.toggle(third["id"], "status", now=before)  # 등록완료
        self.store.toggle(third["id"], "status", now=before)  # 고민중
        self.store.toggle(third["id"], "status", now=before)  # 미등록
        items = self.store.load()
        unpaid = trials.filter_trials(items, status=trials.FILTER_UNPAID, today="2026-12-07", now=before)
        self.assertEqual([t["name"] for t in unpaid], ["박민서", "김지영", "오지훈"])
        unregistered = trials.filter_trials(items, status=trials.FILTER_UNREGISTERED, now=before)
        self.assertEqual([t["name"] for t in unregistered], ["김지영"])

    def test_past_pre_becomes_unregistered(self):
        # 체험일시가 지났는데 아직 `체험전`이면 `미등록`으로 보이고 그 필터에 들어간다.
        self.seed()
        after = "2026-12-07T23:00:00"
        items = self.store.load()
        names = [t["name"] for t in trials.filter_trials(items, status=trials.FILTER_UNREGISTERED, now=after)]
        self.assertEqual(names, ["박민서", "김지영", "오지훈"])  # 12-07 19:00·14:00·12-04 20:00 은 지났다
        self.assertEqual(trials.effective_status(items[0], after), "pre")  # 12-08 11:00 은 아직
        saved = [t for t in items if t["name"] == "오지훈"][0]
        # 저장된 값은 그대로다 — 날짜를 미래로 고치면 다시 `체험전` 이 된다.
        self.assertEqual(self.store.get(saved["id"])["status"], "pre")
        self.assertEqual(trials.effective_status(dict(saved, date="2027-01-04"), after), "pre")

    def test_explicit_statuses_survive_past_dates(self):
        after = "2026-12-07T23:00:00"
        for status in ("registered", "thinking", "none", "cancelled"):
            item = {"date": "2026-12-04", "time": "20:00", "status": status}
            self.assertEqual(trials.effective_status(item, after), status)

    def test_cancelled_is_saved_and_left_out_of_unpaid(self):
        after = "2026-12-01T09:00:00"
        item = self.add(status="cancelled", paid=False)
        self.assertEqual(self.store.get(item["id"])["status"], "cancelled")
        self.assertEqual(trials.view(item)["status_label"], "취소")
        self.assertEqual(trials.filter_trials(self.store.load(), status=trials.FILTER_UNPAID, now=after), [])
        self.assertEqual(trials.summarize(self.store.load(), now=after)["cancelled"], 1)

    def test_switch_away_from_cancelled_keeps_paid_value(self):
        item = self.add(status="cancelled", paid=True, date="2099-12-07")
        with self.assertRaises(trials.TrialError):
            self.store.toggle(item["id"], "paid")
        changed = self.store.toggle(item["id"], "status")  # 취소 → 체험전(미래)
        self.assertTrue(changed["paid"])
        self.assertEqual(changed["status"], "pre")

    def test_search_by_name_and_phone(self):
        items = self.seed()
        self.assertEqual([t["name"] for t in trials.filter_trials(items, query="지")], ["김지영", "오지훈"])
        self.assertEqual([t["name"] for t in trials.filter_trials(items, query="7740")], ["정하은"])
        self.assertEqual(
            [t["name"] for t in trials.filter_trials(items, query="010-9182")], ["박민서"]
        )
        self.assertEqual(trials.filter_trials(items, query="없는사람"), [])

    def test_filters_combine(self):
        items = self.seed()
        out = trials.filter_trials(items, kinds=["personal"], status=trials.FILTER_TODAY, query="김", today="2026-12-07")
        self.assertEqual([t["name"] for t in out], ["김지영"])
        self.assertEqual(trials.today_count(items, kinds=["personal"], today="2026-12-07"), 1)

    def test_summarize_and_view(self):
        before = "2026-12-01T09:00:00"
        items = self.seed()
        counts = trials.summarize(items, today="2026-12-07", now=before)
        self.assertEqual(counts["total"], 4)
        self.assertEqual(counts["today"], 2)
        self.assertEqual(counts["unpaid"], 4)
        self.assertEqual(counts["unregistered"], 0)
        view = trials.view(items[1], before)
        self.assertEqual(view["phone_text"], "010-9182-4401")
        self.assertEqual(view["kind_label"], "그룹")
        self.assertEqual(view["status_label"], "체험전")
        self.assertEqual(view["effective_status"], "pre")


if __name__ == "__main__":
    unittest.main()
