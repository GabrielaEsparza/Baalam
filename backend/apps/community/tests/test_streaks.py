from datetime import time, timedelta

from django.test import TestCase
from django.utils import timezone

from apps.accounts.services import ServiceError, delete_account, set_role
from apps.common import month_key, today
from apps.community import streaks
from apps.community.models import Buddy
from apps.memberships.tests.test_services import make_member, make_plans, pay
from apps.nutrition.models import FoodLog, NutritionGoal
from apps.reminders.models import SentReminder
from apps.schedule.models import Booking, Schedule, Session
from apps.schedule.services import generate_sessions
from apps.training.models import Exercise, SetLog, WorkoutSession


def trained(member, d):
    """Entrenamiento real: sesión con al menos una serie palomeada."""
    ws = WorkoutSession.objects.create(member=member, date=d, started_at=timezone.now())
    ex, _ = Exercise.objects.get_or_create(name_es="Sentadilla")
    SetLog.objects.create(session=ws, exercise=ex, set_number=1, reps=10, done=True)
    return ws


def eat(member, days_ago: int, kcal: float):
    FoodLog.objects.create(
        member=member, date=today() - timedelta(days=days_ago), meal="lunch", food_name="Comida", amount=1, kcal=kcal
    )


class IndividualStreakTests(TestCase):
    def setUp(self):
        self.rutina, _ = make_plans()
        self.m = make_member()
        pay(self.m, self.rutina)
        NutritionGoal.objects.create(member=self.m, kcal=2000)

    def test_food_logs_do_not_count_for_any_streak(self):
        for d in range(0, 10):
            eat(self.m, d, 1500)
        ind = streaks.individual(self.m)
        self.assertNotIn("kcal", ind)
        self.assertEqual((ind["overall"]["days"], ind["training"]["days"]), (0, 0))

    def test_opening_routine_without_done_sets_is_not_training(self):
        # Abrió la rutina (o marcó y desmarcó una serie) pero no entrenó: no hay racha.
        ws = WorkoutSession.objects.create(member=self.m, date=today(), started_at=timezone.now())
        ex = Exercise.objects.create(name_es="Press")
        SetLog.objects.create(session=ws, exercise=ex, set_number=1, done=False)
        ind = streaks.individual(self.m)
        self.assertEqual((ind["overall"]["days"], ind["overall"]["today_done"]), (0, False))
        SetLog.objects.filter(session=ws).update(done=True)
        self.assertEqual(streaks.individual(self.m)["overall"]["days"], 1)

    def test_routine_today_says_training_day_without_changing_streak(self):
        from apps.training import services as ts
        from apps.training.models import Exercise

        self.assertFalse(streaks.individual(self.m)["overall"]["today_is_training"])
        ex = Exercise.objects.create(name_es="Sentadilla")
        ts.save_day(self.m, today().weekday(), label="", focus="", items=[{"exercise_id": ex.id, "sets": 3, "reps": 10}])
        ind = streaks.individual(self.m)
        self.assertTrue(ind["overall"]["today_is_training"])
        self.assertEqual((ind["overall"]["days"], ind["overall"]["today_done"]), (0, False))

    def test_training_streak_counts_booked_days_and_skips_rest_days(self):
        sch = Schedule.objects.create(name="Piso", type="open_gym", weekdays=list(range(7)), start_time=time(23, 0))
        t = today()
        generate_sessions(t - timedelta(days=6), t)
        for ago in (6, 4, 2):  # días con reserva; los demás son descanso
            s = Session.objects.get(schedule=sch, date=t - timedelta(days=ago))
            Booking.objects.create(member=self.m, session=s, month=month_key(s.date))
        for ago in (4, 2):
            trained(self.m, t - timedelta(days=ago))
        tr = streaks.individual(self.m)["training"]
        self.assertEqual(tr["days"], 2)  # el de hace 6 días no lo registró
        self.assertFalse(tr["today_is_training"])


class BuddyTests(TestCase):
    def setUp(self):
        rutina, _ = make_plans()
        self.a = make_member("gabriela@t.mx")
        self.b = make_member("sofia@t.mx")
        for u, g in ((self.a, "a"), (self.b, "o")):
            pay(u, rutina)
            u.profile.greeting = g
            u.profile.full_name = "Gabriela Ruiz" if u == self.a else "Sofío Torres"
            u.profile.status = "active"
            u.profile.save()

    def test_invite_accept_nudge_and_trained_notice(self):
        found = streaks.search(self.a, "sof")
        self.assertEqual([r["id"] for r in found], [self.b.id])
        inv = streaks.invite(self.a, self.b.id)
        self.assertEqual(streaks.overview(self.b)["invites_in"][0]["person"]["id"], self.a.id)
        with self.assertRaises(ServiceError):
            streaks.invite(self.a, self.b.id)  # ya la envió
        streaks.accept(self.b, inv["id"])
        ov = streaks.overview(self.a)
        self.assertEqual(ov["buddies"][0]["person"]["label"], "gym bro")
        self.assertEqual(streaks.label(self.a), "gym sis")

        with self.assertRaises(ServiceError):
            streaks.nudge(self.a, inv["id"])  # hoy le toca descanso: no hay a qué recordarle
        self.book(self.b, 0)
        streaks.nudge(self.a, inv["id"])
        with self.assertRaises(ServiceError):
            streaks.nudge(self.a, inv["id"])  # una vez al día
        self.assertEqual(SentReminder.objects.filter(user=self.b, kind="bud_nudge").count(), 1)
        streaks.notify_trained(self.a)
        streaks.notify_trained(self.a)
        self.assertEqual(SentReminder.objects.filter(user=self.b, kind="bud_train").count(), 1)

    def test_mutual_invite_accepts_and_more_than_one_buddy(self):
        c = make_member("tercera@t.mx")
        streaks.invite(self.b, self.a.id)
        streaks.invite(self.a, self.b.id)  # ya la había invitado: queda aceptada
        streaks.invite(self.a, c.id)
        ov = streaks.overview(self.a)
        self.assertEqual(len(ov["buddies"]), 1)
        self.assertEqual(len(ov["invites_out"]), 1)

    def book(self, member, days_ago: int):
        if not hasattr(self, "sch"):
            self.sch = Schedule.objects.create(name="Piso", type="open_gym", weekdays=list(range(7)), start_time=time(23, 0))
            generate_sessions(today() - timedelta(days=12), today())
        s = Session.objects.get(schedule=self.sch, date=today() - timedelta(days=days_ago))
        Booking.objects.create(member=member, session=s, month=month_key(s.date))

    def train(self, member, days_ago: int):
        trained(member, today() - timedelta(days=days_ago))

    def pair(self):
        return streaks.overview(self.a)["buddies"][0]["streak"]

    def test_pair_streak_counts_only_training_and_skips_rest_days(self):
        inv = streaks.invite(self.a, self.b.id)
        streaks.accept(self.b, inv["id"])
        Buddy.objects.filter(id=inv["id"]).update(since=today() - timedelta(days=10))
        for d in range(0, 10):  # comer bien no cuenta para la racha juntos
            eat(self.a, d, 1000)
            eat(self.b, d, 1000)
        self.assertEqual(self.pair()["days"], 0)
        for d in (6, 4, 2, 0):
            self.book(self.a, d)
        for d in (6, 3, 2, 0):
            self.book(self.b, d)
        for d in (6, 4, 2):
            self.train(self.a, d)
        for d in (6, 3, 2):
            self.train(self.b, d)
        # Solo suman los días 6 y 2 (entrenaron los dos). Días 5 y 1: descanso de ambos. Día 4 solo le tocaba
        # a A y día 3 solo a B: entrenaron, así que no rompen, pero tampoco suman.
        s = self.pair()
        self.assertEqual((s["days"], s["me_state"], s["them_state"]), (2, "pending", "pending"))
        self.train(self.a, 0)
        s = self.pair()
        self.assertEqual((s["days"], s["me_today"], s["them_today"]), (2, True, False))  # falta B para sumar hoy
        self.train(self.b, 0)
        self.assertEqual(self.pair()["days"], 3)

    def test_pair_weekend_counts_only_if_both_train(self):
        inv = streaks.invite(self.a, self.b.id)
        streaks.accept(self.b, inv["id"])
        Buddy.objects.filter(id=inv["id"]).update(since=today() - timedelta(days=10))
        for d in (5, 4):  # p. ej. sábado y domingo: solo A entrena, sin reserva de nadie
            self.train(self.a, d)
        for d in (3, 2):  # entrenan los dos
            for u in (self.a, self.b):
                self.book(u, d)
                self.train(u, d)
        self.assertEqual(self.pair()["days"], 2)

    def test_pair_streak_breaks_when_one_misses_and_starts_when_accepted(self):
        inv = streaks.invite(self.a, self.b.id)
        streaks.accept(self.b, inv["id"])
        Buddy.objects.filter(id=inv["id"]).update(since=today() - timedelta(days=4))
        for d in (8, 3, 2, 1):
            self.book(self.a, d)
            self.train(self.a, d)
        self.book(self.b, 2)  # le tocaba y no entrenó: rompe
        self.book(self.b, 1)
        self.train(self.b, 1)
        s = self.pair()
        self.assertEqual((s["days"], s["me_state"], s["them_state"]), (1, "rest", "rest"))

    def test_coaches_cannot_and_deleting_account_removes_links(self):
        coach = make_member("coach@t.mx")
        set_role(coach, "coach")
        with self.assertRaises(ServiceError):
            streaks.invite(coach, self.a.id)
        with self.assertRaises(ServiceError):
            streaks.invite(self.a, coach.id)
        streaks.invite(self.a, self.b.id)
        delete_account(self.b, "sentadilla-123")
        self.assertFalse(Buddy.objects.exists())


class WildcardTests(TestCase):
    def setUp(self):
        from apps.community.models import Wildcard  # noqa: F401

        rutina, _ = make_plans()
        self.m = make_member()
        pay(self.m, rutina)
        self.coach = make_member("coach@t.mx")
        set_role(self.coach, "coach")
        self.sch = Schedule.objects.create(name="Piso", type="open_gym", weekdays=list(range(7)), start_time=time(23, 0))
        t = today()
        generate_sessions(t - timedelta(days=3), t)
        for ago in (0, 1, 2, 3):
            s = Session.objects.get(schedule=self.sch, date=t - timedelta(days=ago))
            Booking.objects.create(member=self.m, session=s, month=month_key(s.date))
        for ago in (2, 3):
            trained(self.m, t - timedelta(days=ago))
        # Las pruebas suponen que aún no son las 10 p. m. (a esa hora el comodín de hoy se ofrece primero).
        from unittest import mock

        noon = mock.patch("apps.community.streaks.now", return_value=timezone.localtime().replace(hour=12, minute=0))
        noon.start()
        self.addCleanup(noon.stop)

    def test_missed_yesterday_request_then_coach_approves(self):
        ind = streaks.individual(self.m)
        self.assertEqual(ind["training"]["days"], 0)  # ayer no entrenó: se rompió
        self.assertEqual(ind["wildcard"]["available_for"], today() - timedelta(days=1))
        with self.assertRaises(ServiceError):
            streaks.request_wildcard(self.m, "")  # hay que decir por qué
        w = streaks.request_wildcard(self.m, "Enfermedad")
        self.assertEqual(streaks.individual(self.m)["training"]["days"], 2)  # por aprobar: no rompe
        self.assertEqual([r["id"] for r in streaks.pending_wildcards()], [w["id"]])
        streaks.decide_wildcard(self.coach, w["id"], True)
        self.assertEqual(streaks.individual(self.m)["training"]["days"], 3)  # aprobado: cuenta
        with self.assertRaises(ServiceError):
            streaks.decide_wildcard(self.coach, w["id"], False)

    def test_one_per_week_and_rejected_breaks(self):
        from unittest import mock

        w = streaks.request_wildcard(self.m, "Lesión")
        streaks.decide_wildcard(self.coach, w["id"], False)
        self.assertEqual(streaks.individual(self.m)["training"]["days"], 0)
        late = timezone.localtime().replace(hour=22, minute=30)
        with mock.patch("apps.community.streaks.now", return_value=late):
            day = streaks.wildcard_offer_day(self.m)
            same_week = streaks.week_bounds(day)[0] == streaks.week_bounds(today() - timedelta(days=1))[0]
            # el rechazado no gasta el comodín de la semana
            self.assertEqual(day, today())
            w2 = streaks.request_wildcard(self.m, "Trabajo")
            self.assertEqual(w2["date"], today())
            if same_week:
                self.assertIsNone(streaks.wildcard_offer_day(self.m))

    def test_coach_endpoints_and_member_cannot_decide(self):
        w = streaks.request_wildcard(self.m, "Enfermedad")
        self.client.force_login(self.m)
        r = self.client.post(f"/api/coach/wildcards/{w['id']}/decide", {"approve": True}, content_type="application/json")
        self.assertEqual(r.status_code, 403)
        self.client.force_login(self.coach)
        self.assertEqual(len(self.client.get("/api/coach/wildcards").json()), 1)
        r = self.client.post(f"/api/coach/wildcards/{w['id']}/decide", {"approve": True}, content_type="application/json")
        self.assertEqual(r.json()["status"], "approved")


class MilestoneTests(TestCase):
    def setUp(self):
        rutina, _ = make_plans()
        self.m = make_member()
        self.other = make_member("otra@t.mx")
        for u in (self.m, self.other):
            pay(u, rutina)
        # 30 días de calendario con la racha viva: entrena cada tercer día (los demás son descanso).
        sch = Schedule.objects.create(name="Piso", type="open_gym", weekdays=list(range(7)), start_time=time(23, 0))
        t = today()
        generate_sessions(t - timedelta(days=30), t)
        for ago in range(2, 32, 3):  # del día 29 atrás a ayer: 30 días de calendario
            s = Session.objects.get(schedule=sch, date=t - timedelta(days=ago))
            Booking.objects.create(member=self.m, session=s, month=month_key(s.date))
            trained(self.m, s.date)

    def test_one_month_is_announced_once_and_respects_hidden_podium(self):
        from apps.community.models import StreakMilestone

        self.assertEqual(streaks.individual(self.m)["overall"]["days"], 10)  # 10 entrenamientos en 30 días
        streaks.individual(self.m)
        streaks.sweep_milestones()
        self.assertEqual(StreakMilestone.objects.filter(member=self.m, months=1).count(), 1)
        stars = streaks.recent_milestones(self.other)
        self.assertEqual([(s["member_id"], s["months"], s["is_me"]) for s in stars], [(self.m.id, 1, False)])
        self.m.profile.show_in_podium = False
        self.m.profile.save()
        self.assertEqual(streaks.recent_milestones(self.other), [])
        self.assertTrue(streaks.recent_milestones(self.m)[0]["is_me"])  # ella sí lo ve
