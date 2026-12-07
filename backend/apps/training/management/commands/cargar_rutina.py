"""Carga la rutina de un día a un miembro desde un JSON (sesiones, secciones y ejercicios).

Uso (sin --confirmar solo muestra lo que haría):
    python manage.py cargar_rutina --nombre "Ana Pérez" --dia lunes --json-b64 <base64> [--confirmar] [--reemplazar]
    python manage.py cargar_rutina --email ana@x.mx --dia 0 --archivo rutina.json --confirmar

Formato:
    {"sessions": [{"label": "Mañana", "focus": "Spinning", "sectioned": true,
                   "items": [{"name": "Spinning", "section": "cardio", "sets": 1, "duration_s": 2400,
                              "rest_s": 0, "superset": "", "notes": ""}]}]}
Cada ejercicio se busca por nombre en la biblioteca; si no existe se crea como ejercicio propio.
"""
import base64
import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Profile
from apps.training import services as ts
from apps.training.models import Exercise

DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]


def _dia(v: str) -> int:
    v = v.strip().lower().replace("é", "e").replace("á", "a")
    if v.isdigit() and 0 <= int(v) <= 6:
        return int(v)
    if v in DIAS:
        return DIAS.index(v)
    raise CommandError("Día inválido: usa lunes…domingo o 0…6.")


class Command(BaseCommand):
    help = "Carga la rutina de un día a un miembro desde un JSON."

    def add_arguments(self, p):
        who = p.add_mutually_exclusive_group(required=True)
        who.add_argument("--nombre")
        who.add_argument("--email")
        p.add_argument("--dia", required=True)
        src = p.add_mutually_exclusive_group(required=True)
        src.add_argument("--archivo")
        src.add_argument("--json-b64")
        p.add_argument("--confirmar", action="store_true", help="Guardar (sin esto solo muestra)")
        p.add_argument("--reemplazar", action="store_true", help="Reemplazar si el día ya tiene rutina")

    def handle(self, *a, **o):
        User = get_user_model()
        if o["email"]:
            users = list(User.objects.filter(email__iexact=o["email"].strip()))
        else:
            users = [p.user for p in Profile.objects.filter(full_name__iexact=o["nombre"].strip()).select_related("user")]
        if len(users) != 1:
            raise CommandError(f"Se encontraron {len(users)} cuentas con ese dato; debe ser exactamente 1.")
        member = users[0]
        weekday = _dia(o["dia"])
        raw = open(o["archivo"], encoding="utf-8").read() if o["archivo"] else base64.b64decode(o["json_b64"]).decode()
        data = json.loads(raw)
        sessions = data["sessions"]
        if not 1 <= len(sessions) <= ts.MAX_SLOTS:
            raise CommandError(f"De 1 a {ts.MAX_SLOTS} sesiones.")

        current = ts.routine_detail(member)["days"].get(weekday) or []
        name = DIAS[weekday]
        self.stdout.write(f"Miembro: {member.profile.full_name} ({member.email}) · {name}")
        if current:
            self.stdout.write(f"Ya tiene {len(current)} sesión(es) el {name}: {[s['label'] for s in current]}")
            if not o["reemplazar"]:
                raise CommandError("Ese día ya tiene rutina. Agrega --reemplazar para sustituirla.")

        new_ex = sorted(
            {
                it["name"].lower()
                for s in sessions
                for it in s["items"]
                if not Exercise.objects.filter(name_es__iexact=it["name"], active=True).exists()
            }
        )
        for n, s in enumerate(sessions, start=1):
            self.stdout.write(f"\nSesión {n}: {s.get('label', '')} · {s.get('focus', '')} · secciones={bool(s.get('sectioned'))}")
            for it in s["items"]:
                work = f"{it['duration_s']} s" if it.get("duration_s") else f"{it.get('reps')}" + (f"–{it['reps_max']}" if it.get("reps_max") else "")
                self.stdout.write(f"  [{it.get('section') or '-'}] {it['name']}: {it.get('sets', 1)} × {work} · descanso {it.get('rest_s', 0)} s")
        self.stdout.write(f"\nEjercicios nuevos en la biblioteca: {len(new_ex)}")

        if not o["confirmar"]:
            self.stdout.write(self.style.WARNING("\nVista previa: no se guardó nada. Agrega --confirmar para guardar."))
            return

        with transaction.atomic():
            ex_ids = {}
            for s in sessions:
                for it in s["items"]:
                    key = it["name"].lower()
                    if key in ex_ids:
                        continue
                    ex = Exercise.objects.filter(name_es__iexact=it["name"], active=True).first()
                    if not ex:
                        ex = ts.create_custom(name=it["name"], muscle_group=it.get("muscle_group", ""))
                    ex_ids[key] = ex.id
            for n, s in enumerate(sessions, start=1):
                ts.save_day(
                    member,
                    weekday,
                    label=s.get("label", ""),
                    focus=s.get("focus", ""),
                    sectioned=bool(s.get("sectioned")),
                    slot=n,
                    items=[
                        {
                            "exercise_id": ex_ids[it["name"].lower()],
                            "sets": it.get("sets", 1),
                            "reps": None if it.get("duration_s") else it.get("reps"),
                            "reps_max": it.get("reps_max"),
                            "duration_s": it.get("duration_s"),
                            "rest_s": it.get("rest_s", 0),
                            "superset_group": it.get("superset", ""),
                            "notes": it.get("notes", ""),
                            "section": it.get("section", ""),
                        }
                        for it in s["items"]
                    ],
                )
            # Si antes tenía más sesiones ese día, se quitan las que sobran.
            ts.active_routine(member).days.filter(weekday=weekday, slot__gt=len(sessions)).delete()
        self.stdout.write(self.style.SUCCESS(f"Listo: rutina del {name} guardada ({len(sessions)} sesiones)."))
