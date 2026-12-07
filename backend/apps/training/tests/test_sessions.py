"""Hasta 3 sesiones por día y sesiones divididas en secciones (opcional)."""
from decimal import Decimal

from django.test import TestCase

from apps.accounts.services import ServiceError
from apps.common import today
from apps.memberships.tests.test_services import make_member, make_plans, pay
from apps.podium.models import PointsLedger
from apps.training import services as ts
from apps.training.models import Exercise, WorkoutSession


class SessionsTests(TestCase):
    def setUp(self):
        self.m = make_member("ses@t.mx")
        pay(self.m, make_plans()[0])
        self.wd = today().weekday()
        names = ("Bici", "Sentadilla", "Press", "Remo", "Caminadora", "Isquios")
        self.bike, self.squat, self.press, self.row, self.tread, self.stretch = (
            Exercise.objects.create(name_es=n) for n in names
        )

    def it(self, ex, section="", sets=1, group=""):
        return {"exercise_id": ex.id, "sets": sets, "reps": 10, "section": section, "superset_group": group}

    def test_up_to_three_sessions_per_day(self):
        for slot in (1, 2, 3):
            ts.save_day(self.m, 0, label=f"S{slot}", focus="", items=[self.it(self.squat)], slot=slot)
        with self.assertRaises(ServiceError):
            ts.save_day(self.m, 0, label="S4", focus="", items=[self.it(self.squat)], slot=4)
        days = ts.routine_detail(self.m)["days"][0]
        self.assertEqual([(d["slot"], d["label"]) for d in days], [(1, "S1"), (2, "S2"), (3, "S3")])

    def test_empty_session_is_removed(self):
        ts.save_day(self.m, 0, label="", focus="", items=[self.it(self.squat)], slot=2)
        ts.save_day(self.m, 0, label="", focus="", items=[], slot=2)
        self.assertNotIn(0, ts.routine_detail(self.m)["days"])

    def test_sectioned_orders_by_section_and_supersets_stay_inside(self):
        items = [
            self.it(self.stretch, "stretch"),
            self.it(self.squat, "strength", group="x"),
            self.it(self.bike, "warmup"),
            self.it(self.press, "strength", group="x"),
            self.it(self.tread, "cardio", group="x"),  # misma marca pero otra sección: no se une
            self.it(self.row),  # sin sección = pesas
        ]
        d = ts.save_day(self.m, 0, label="", focus="", items=items, sectioned=True)
        got = [(i["exercise"]["name"], i["section"], i["superset_group"]) for i in d["items"]]
        self.assertEqual(
            got,
            [
                ("Bici", "warmup", ""),
                ("Sentadilla", "strength", "A"),
                ("Press", "strength", "A"),
                ("Remo", "strength", ""),
                ("Caminadora", "cardio", ""),
                ("Isquios", "stretch", ""),
            ],
        )
        self.assertTrue(d["sectioned"])

    def test_not_sectioned_keeps_coach_order(self):
        items = [self.it(self.stretch, "stretch"), self.it(self.bike, "warmup")]
        d = ts.save_day(self.m, 0, label="", focus="", items=items)
        self.assertEqual([i["exercise"]["name"] for i in d["items"]], ["Isquios", "Bici"])
        self.assertFalse(d["sectioned"])

    def test_member_sees_all_sessions_and_finishes_each(self):
        ts.save_day(self.m, self.wd, label="Mañana", focus="Cardio", items=[self.it(self.bike, sets=1)], slot=1)
        ts.save_day(self.m, self.wd, label="Tarde", focus="Pierna", items=[self.it(self.squat, sets=2)], slot=2)
        w = ts.today_workout(self.m)
        self.assertEqual([s["label"] for s in w["sessions"]], ["Mañana", "Tarde"])
        self.assertEqual(w["options"][0]["sessions"], 2)

        brief = ts.today_workout_brief(self.m)
        self.assertEqual((brief["title"], brief["sessions"], brief["sessions_done"]), ("Mañana", 2, 0))

        tarde = w["sessions"][1]
        for n in (1, 2):
            ts.log_set(self.m, item_id=tarde["items"][0]["id"], set_number=n, weight_kg=Decimal("50"), reps=10)
        res = ts.finish_session(self.m, tarde["id"])
        self.assertEqual((res["sets_done"], res["sets_planned"], res["completed"]), (2, 2, True))
        self.assertEqual(WorkoutSession.objects.filter(member=self.m, date=today()).count(), 1)

        w = ts.today_workout(self.m)
        self.assertIsNone(w["sessions"][0]["session"])
        self.assertIsNotNone(w["sessions"][1]["session"]["finished_at"])
        brief = ts.today_workout_brief(self.m)
        self.assertEqual((brief["title"], brief["sessions_done"], brief["status"]), ("Mañana", 1, "in_progress"))

        # La segunda sesión terminada no vuelve a dar puntos de entrenamiento ese día.
        ts.log_set(self.m, item_id=w["sessions"][0]["items"][0]["id"], set_number=1, reps=20)
        ts.finish_session(self.m, w["sessions"][0]["id"])
        self.assertEqual(PointsLedger.objects.filter(member=self.m, reason=PointsLedger.Reason.WORKOUT).count(), 1)
        self.assertEqual(ts.today_workout_brief(self.m)["status"], "done")

    def test_copy_day_copies_every_session_and_trims_extra(self):
        ts.save_day(self.m, 0, label="A1", focus="", items=[self.it(self.bike, "warmup")], slot=1, sectioned=True)
        ts.save_day(self.m, 0, label="A2", focus="", items=[self.it(self.squat)], slot=2)
        for slot in (1, 2, 3):
            ts.save_day(self.m, 3, label=f"old{slot}", focus="", items=[self.it(self.row)], slot=slot)
        ts.copy_day(self.m, 0, 3)
        days = ts.routine_detail(self.m)["days"][3]
        self.assertEqual([(d["slot"], d["label"], d["sectioned"]) for d in days], [(1, "A1", True), (2, "A2", False)])
        self.assertEqual(days[0]["items"][0]["section"], "warmup")

    def test_swap_brings_all_sessions_of_that_day(self):
        other = (self.wd + 1) % 7
        ts.save_day(self.m, other, label="M", focus="", items=[self.it(self.bike)], slot=1)
        ts.save_day(self.m, other, label="T", focus="", items=[self.it(self.squat)], slot=2)
        w = ts.swap_day(self.m, other)
        self.assertEqual([s["label"] for s in w["sessions"]], ["M", "T"])

    def test_api_slot_and_finish_by_day(self):
        self.client.force_login(self.m)
        coach = make_member("coach-ses@t.mx")
        coach.profile.role = "coach"
        coach.profile.save()
        self.client.force_login(coach)
        r = self.client.put(
            f"/api/coach/routines/{self.m.id}/days/{self.wd}?slot=2",
            {"label": "Tarde", "sectioned": True, "items": [self.it(self.tread, "cardio")]},
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["slot"], r.json()["items"][0]["section"]), (2, "cardio"))

        self.client.force_login(self.m)
        w = self.client.get("/api/workouts/today").json()
        item = w["sessions"][0]["items"][0]
        self.client.post("/api/workouts/today/sets", {"item_id": item["id"], "set_number": 1, "reps": 600}, content_type="application/json")
        r = self.client.post(f"/api/workouts/today/finish?day_id={w['sessions'][0]['id']}")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["completed"])


class LoadRoutineCommandTests(TestCase):
    def test_preview_saves_nothing_then_confirm_and_no_overwrite(self):
        import base64
        import json

        from django.core.management import call_command
        from django.core.management.base import CommandError

        m = make_member("cmd@t.mx")
        pay(m, make_plans()[0])
        data = {"sessions": [
            {"label": "Mañana", "focus": "Spinning", "sectioned": True,
             "items": [{"name": "Spinning moderado", "section": "cardio", "sets": 1, "duration_s": 2400}]},
            {"label": "Tarde", "focus": "Glúteo", "sectioned": True,
             "items": [{"name": "Hip thrust", "section": "strength", "sets": 4, "reps": 8, "reps_max": 10, "rest_s": 150},
                       {"name": "Postura del niño", "section": "stretch", "sets": 2, "duration_s": 30}]},
        ]}
        b64 = base64.b64encode(json.dumps(data).encode()).decode()
        args = ["--email", "cmd@t.mx", "--dia", "lunes", "--json-b64", b64]
        call_command("cargar_rutina", *args)
        self.assertNotIn(0, ts.routine_detail(m)["days"])
        self.assertFalse(Exercise.objects.filter(name_es="Hip thrust").exists())

        call_command("cargar_rutina", *args, "--confirmar")
        days = ts.routine_detail(m)["days"][0]
        self.assertEqual([(d["label"], d["sectioned"], len(d["items"])) for d in days], [("Mañana", True, 1), ("Tarde", True, 2)])
        self.assertEqual(days[1]["items"][0]["reps_max"], 10)

        with self.assertRaises(CommandError):
            call_command("cargar_rutina", *args, "--confirmar")
        call_command("cargar_rutina", *args, "--confirmar", "--reemplazar")
        self.assertEqual(Exercise.objects.filter(name_es="Hip thrust").count(), 1)
