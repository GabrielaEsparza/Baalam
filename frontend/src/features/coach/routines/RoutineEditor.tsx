import { Fragment, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Copy,
  Dumbbell,
  Link2,
  Pencil,
  Plus,
  Repeat,
  Trash2,
  Unlink,
  X,
} from "lucide-react";
import { api, unwrap } from "@/api/client";
import type { Exercise, RoutineDay, RoutineItem, Section } from "@/api/types";
import { Avatar } from "@/components/Avatar";
import { ExerciseMedia } from "@/components/ExerciseMedia";
import {
  Button,
  Card,
  EmptyState,
  ErrorBox,
  Input,
  Sheet,
  Spinner,
  Switch,
  cx,
} from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { WD_SHORT, WEEKDAYS } from "@/lib/format";
import { tr } from "@/lib/exercise-i18n";
import { MAX_SESSIONS, SECTIONS, sessionName, sectionOf } from "@/lib/sections";
import { ExerciseLibrary } from "./ExerciseLibrary";
import {
  ExerciseDetailSheet,
  ItemSheet,
  itemSummary,
  newDraft,
  type ItemDraft,
} from "./ExerciseSheets";
import { putDay, routineKey, useMemberRoutine } from "./routineApi";
import { useMe } from "@/app/session";

type Draft = Omit<RoutineItem, "id" | "order" | "section"> & {
  id?: number;
  order?: number;
  section?: Section | "";
};

/** `self`: el miembro arma su propia rutina (si la cuenta principal se lo permite). */
export default function RoutineEditor({ self = false }: { self?: boolean }) {
  const { data: me } = useMe();
  const param = Number(useParams().id);
  const memberId = self ? (me?.id ?? 0) : param;
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, error, refetch } = useMemberRoutine(memberId);
  const [weekday, setWeekday] = useState<number | null>(null);
  const [slot, setSlot] = useState(1);
  const [picker, setPicker] = useState(false);
  const [pickSection, setPickSection] = useState<Section | "">("");
  const [editing, setEditing] = useState<{
    draft: ItemDraft;
    index: number | null;
  } | null>(null);
  const [detail, setDetail] = useState<Exercise | null>(null);
  const [copyOpen, setCopyOpen] = useState(false);

  // Día inicial: el primer día que reservó (o hoy).
  useEffect(() => {
    if (data && weekday === null)
      setWeekday(data.booked_weekdays[0] ?? (new Date().getDay() + 6) % 7);
  }, [data, weekday]);

  const sessions: RoutineDay[] = useMemo(
    () => (data && weekday !== null && data.days[String(weekday)]) || [],
    [data, weekday],
  );
  // Sesión vacía (todavía sin guardar) para el día o la sesión nueva.
  const day: RoutineDay = useMemo(
    () =>
      sessions.find((d) => d.slot === slot) ?? {
        id: null,
        weekday: weekday ?? 0,
        slot,
        label: "",
        focus: "",
        sectioned: false,
        items: [],
      },
    [sessions, slot, weekday],
  );
  const [label, setLabel] = useState("");
  const [focus, setFocus] = useState("");
  const [sectioned, setSectioned] = useState(false);
  useEffect(() => {
    setLabel(day.label);
    setFocus(day.focus);
    setSectioned(day.sectioned);
  }, [day.label, day.focus, day.sectioned, weekday, slot]);

  const pickWeekday = (i: number) => {
    setWeekday(i);
    setSlot(data?.days[String(i)]?.[0]?.slot ?? 1);
  };

  const save = useMutation({
    mutationFn: ({ items, split = sectioned }: { items: Draft[]; split?: boolean }) =>
      putDay(qc, memberId, weekday!, slot, { label, focus, sectioned: split, items }).then((r) => {
        if (self) qc.invalidateQueries({ queryKey: ["workout-today"] });
        return r;
      }),
    onError: (e) => {
      toast((e as Error).message, "error");
      qc.invalidateQueries({ queryKey: routineKey(memberId) });
    },
  });
  const copy = useMutation({
    mutationFn: (to: number) =>
      unwrap(
        api.POST("/api/coach/routines/{member_id}/copy", {
          params: { path: { member_id: memberId } },
          body: { from_weekday: weekday!, to_weekday: to },
        }),
      ),
    onSuccess: (_, to) => {
      toast(`Copiado al ${WEEKDAYS[to].toLowerCase()}`);
      setCopyOpen(false);
      qc.invalidateQueries({ queryKey: routineKey(memberId) });
      qc.invalidateQueries({ queryKey: ["coach", "routine-members"] });
      if (self) qc.invalidateQueries({ queryKey: ["workout-today"] });
    },
    onError: (e) => toast((e as Error).message, "error"),
  });

  if (isLoading || weekday === null) return <Spinner />;
  if (error || !data) return <ErrorBox error={error} onRetry={refetch} />;

  const items = day.items as Draft[];
  const commit = (next: Draft[], msg?: string) =>
    save.mutate({ items: next }, { onSuccess: () => msg && toast(msg) });
  // En una sesión dividida solo se mueve dentro de su sección.
  const sec = (i: number) => sectionOf(items[i]?.section);
  const sameSection = (a: number, b: number) => !sectioned || sec(a) === sec(b);
  const move = (i: number, dir: -1 | 1) => {
    const next = [...items];
    [next[i], next[i + dir]] = [next[i + dir], next[i]];
    commit(next);
  };
  const first = data.member.full_name.split(" ")[0];
  const many = sessions.length > 1;
  const freeSlot = [1, 2, 3].find((n) => !sessions.some((d) => d.slot === n)) ?? null;
  const canAddSession =
    sessions.length < MAX_SESSIONS && freeSlot !== null && sessions.some((d) => d.items.length > 0) && !!day.id;
  const dayCount = (i: number) => (data.days[String(i)] ?? []).reduce((a, d) => a + d.items.length, 0);

  function toggleSections(on: boolean) {
    setSectioned(on);
    if (items.length > 0)
      save.mutate(
        { items, split: on },
        { onSuccess: () => toast(on ? "Sesión dividida en secciones" : "Sesión sin secciones") },
      );
  }

  function removeSession() {
    if (!confirm(`¿Quitar ${sessionName(day, many).toLowerCase()} del ${WEEKDAYS[weekday!].toLowerCase()}?`)) return;
    putDay(qc, memberId, weekday!, slot, { label: "", focus: "", items: [] })
      .then(() => {
        toast("Sesión quitada");
        setSlot(sessions.find((d) => d.slot !== slot)?.slot ?? 1);
        if (self) qc.invalidateQueries({ queryKey: ["workout-today"] });
      })
      .catch((e) => toast((e as Error).message, "error"));
  }

  function openPicker(section: Section | "" = "") {
    setPickSection(section);
    setPicker(true);
  }

  // Superseries: ejercicios seguidos con la misma letra se alternan serie por serie.
  const grp = (i: number) => items[i]?.superset_group || "";
  const linked = (i: number) => !!grp(i) && grp(i) === grp(i + 1);
  function toggleLink(i: number) {
    const links = items.map((_, k) => k < items.length - 1 && linked(k));
    links[i] = !links[i];
    let g = 0;
    const next = items.map((it, k) => {
      const inGroup = links[k] || (k > 0 && links[k - 1]);
      if (inGroup && !(k > 0 && links[k - 1])) g += 1;
      return { ...it, superset_group: inGroup ? `g${g}` : "" };
    });
    commit(
      next,
      links[i] ? "Se alternan serie por serie" : "Ya no se alternan",
    );
  }

  const renderItem = (it: Draft, i: number) => (
    <Fragment key={`${it.exercise.id}-${i}`}>
      {grp(i) && grp(i) !== grp(i - 1) && (
        <li className="flex items-center gap-1.5 pt-3 text-xs font-bold uppercase tracking-wide text-orchid">
          <Repeat className="size-4" /> Alternados · serie por serie
        </li>
      )}
      <li
        className={cx(
          "flex items-center gap-3 py-3",
          grp(i) && "border-l-4 border-orchid pl-2",
        )}
      >
        <button
          onClick={() => setDetail(it.exercise)}
          className="w-16 shrink-0"
          aria-label={`Ver ${it.exercise.name}`}
        >
          <ExerciseMedia ex={it.exercise} className="!rounded-[10px]" />
        </button>
        <div className="min-w-0 flex-1">
          <p className="line-clamp-2 font-semibold first-letter:uppercase leading-snug">
            <span className="mr-1 text-ink-2">{i + 1}.</span>
            {it.exercise.name}
          </p>
          <p className="text-sm text-ink-2">{itemSummary(it)}</p>
          {it.notes && (
            <p className="truncate text-xs text-ink-2">“{it.notes}”</p>
          )}
          {!it.notes && it.exercise.muscle_group && (
            <p className="text-xs text-ink-2">{tr(it.exercise.muscle_group)}</p>
          )}
        </div>
        <div className="grid shrink-0 grid-cols-2 gap-1">
          <IconBtn
            label="Subir"
            disabled={i === 0 || !sameSection(i, i - 1)}
            onClick={() => move(i, -1)}
            icon={ArrowUp}
          />
          <IconBtn
            label="Editar"
            onClick={() =>
              setEditing({
                draft: { ...it, notes: it.notes ?? "", section: sectioned ? sectionOf(it.section) : it.section },
                index: i,
              })
            }
            icon={Pencil}
          />
          <IconBtn
            label="Bajar"
            disabled={i === items.length - 1 || !sameSection(i, i + 1)}
            onClick={() => move(i, 1)}
            icon={ArrowDown}
          />
          <IconBtn
            label="Quitar"
            danger
            onClick={() =>
              commit(
                items.filter((_, j) => j !== i),
                "Ejercicio quitado",
              )
            }
            icon={Trash2}
          />
        </div>
      </li>
      {i < items.length - 1 && sameSection(i, i + 1) && (
        <li
          className={cx(
            "flex justify-center py-0.5",
            linked(i) && "border-l-4 border-orchid",
          )}
        >
          <button
            type="button"
            onClick={() => toggleLink(i)}
            disabled={save.isPending}
            className={cx(
              "flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-semibold transition",
              linked(i)
                ? "text-ink-2 hover:bg-surface-2"
                : "text-orchid hover:bg-orchid/10",
            )}
          >
            {linked(i) ? (
              <Unlink className="size-3.5" />
            ) : (
              <Link2 className="size-3.5" />
            )}
            {linked(i) ? "Separar" : "Alternar con el siguiente"}
          </button>
        </li>
      )}
    </Fragment>
  );

  return (
    <div>
      <Link
        to={self ? "/app/entrenar" : "/coach/rutinas"}
        className="mb-2 inline-flex h-11 items-center gap-1 font-medium text-ink-2 hover:text-ink"
      >
        <ArrowLeft className="size-5" /> {self ? "Entrenar" : "Rutinas"}
      </Link>
      {self ? (
        <header className="mb-5">
          <p className="t-label">Arma tu</p>
          <h1 className="t-h2 text-orchid">Rutina</h1>
        </header>
      ) : (
      <header className="mb-5 flex items-center gap-3">
        <Avatar
          url={data.member.avatar_url}
          name={data.member.full_name}
          size={56}
        />
        <div className="min-w-0">
          <p className="t-label">Rutina de</p>
          <h1 className="t-h2 truncate text-orchid">{data.member.full_name}</h1>
        </div>
      </header>
      )}

      {/* Selector de día */}
      <div className="mb-1 grid grid-cols-7 gap-1.5">
        {WD_SHORT.map((d, i) => {
          const n = dayCount(i);
          const booked = data.booked_weekdays.includes(i);
          return (
            <button
              key={i}
              onClick={() => pickWeekday(i)}
              aria-pressed={weekday === i}
              aria-label={`${WEEKDAYS[i]}${booked ? ", reservado" : ""}, ${n} ejercicios`}
              className={cx(
                "relative flex h-16 flex-col items-center justify-center rounded-btn border font-bold transition",
                weekday === i
                  ? "border-fire-fill bg-fire-fill text-on-fire"
                  : booked
                    ? "border-purple bg-purple/10 text-ink"
                    : "border-line text-ink-2",
              )}
            >
              <span className="text-base">{d}</span>
              <span
                className={cx(
                  "text-[11px] font-semibold",
                  weekday === i ? "text-on-fire/75" : "text-ink-2",
                )}
              >
                {n ? `${n} ej.` : "—"}
              </span>
              {booked && (
                <span
                  className={cx(
                    "absolute right-1 top-1 size-1.5 rounded-full",
                    weekday === i ? "bg-on-fire" : "bg-fire",
                  )}
                />
              )}
            </button>
          );
        })}
      </div>
      <p className="mb-4 text-sm text-ink-2">
        {data.booked_weekdays.length
          ? `${self ? "Reservaste" : `${first} reservó`}: ${data.booked_weekdays.map((d) => WEEKDAYS[d]).join(", ")}.`
          : self
            ? "Aún no reservas tu mes; puedes armar cualquier día."
            : `${first} aún no reserva su mes; puedes armar cualquier día.`}
      </p>

      {/* Sesiones del día (hasta 3) */}
      {(many || canAddSession || !day.id) && sessions.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1.5" role="tablist" aria-label="Sesiones del día">
          {sessions.map((d) => (
            <button
              key={d.slot}
              role="tab"
              aria-selected={d.slot === slot}
              onClick={() => setSlot(d.slot)}
              className={cx(
                "flex h-10 max-w-[12rem] items-center gap-1.5 rounded-full border px-3.5 text-sm font-semibold transition",
                d.slot === slot ? "border-fire-fill bg-fire-fill text-on-fire" : "border-line text-ink-2 hover:text-ink",
              )}
            >
              <span className="truncate">{sessionName(d)}</span>
              <span className={cx("text-xs", d.slot === slot ? "text-on-fire/75" : "text-ink-2")}>{d.items.length}</span>
            </button>
          ))}
          {!day.id && (
            <span className="flex h-10 items-center rounded-full border border-dashed border-fire-fill px-3.5 text-sm font-semibold text-ink">
              Sesión {slot} (nueva)
            </span>
          )}
          {canAddSession && (
            <button
              onClick={() => setSlot(freeSlot!)}
              className="flex h-10 items-center gap-1 rounded-full px-3 text-sm font-semibold text-orchid hover:bg-orchid/10"
            >
              <Plus className="size-4" /> Otra sesión
            </button>
          )}
        </div>
      )}

      <Card className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <p className="t-h2">
            {WEEKDAYS[weekday]}
            {(many || !day.id) && sessions.length > 0 && (
              <span className="text-ink-2"> · Sesión {slot}</span>
            )}
          </p>
          {!data.booked_weekdays.includes(weekday) && (
            <span className="text-xs font-semibold text-ink-2">
              No reservó este día
            </span>
          )}
        </div>
        <div className="grid grid-cols-2 gap-2">
          <Input
            value={label}
            placeholder={many || !day.id ? "Nombre (Mañana)" : "Nombre (Día A)"}
            maxLength={40}
            onChange={(e) => setLabel(e.target.value)}
            onBlur={() =>
              label !== day.label && items.length > 0 && commit(items)
            }
          />
          <Input
            value={focus}
            placeholder="Enfoque (Pierna)"
            maxLength={60}
            onChange={(e) => setFocus(e.target.value)}
            onBlur={() =>
              focus !== day.focus && items.length > 0 && commit(items)
            }
          />
        </div>
        <Switch
          label="Dividir en calentamiento, pesas, cardio y estiramiento"
          checked={sectioned}
          onChange={toggleSections}
        />

        {items.length === 0 && !sectioned ? (
          <EmptyState
            icon={Dumbbell}
            text={`Sin ejercicios el ${WEEKDAYS[weekday].toLowerCase()}.`}
          />
        ) : sectioned ? (
          <div className="space-y-4">
            {SECTIONS.map(({ value, label: secLabel, icon: Icon }) => {
              const idx = items.map((_, i) => i).filter((i) => sec(i) === value);
              return (
                <section key={value} aria-label={secLabel}>
                  <div className="flex items-center justify-between gap-2 border-b border-line pb-1.5">
                    <p className="flex items-center gap-1.5 text-sm font-bold uppercase tracking-wide text-orchid">
                      <Icon className="size-4" /> {secLabel}
                      <span className="font-semibold normal-case tracking-normal text-ink-2">· {idx.length}</span>
                    </p>
                    <button
                      onClick={() => openPicker(value)}
                      aria-label={`Agregar a ${secLabel.toLowerCase()}`}
                      className="flex h-9 items-center gap-1 rounded-full px-2.5 text-sm font-semibold text-orchid hover:bg-orchid/10"
                    >
                      <Plus className="size-4" /> Agregar
                    </button>
                  </div>
                  {idx.length === 0 ? (
                    <p className="py-2 text-sm text-ink-2">Sin ejercicios (opcional).</p>
                  ) : (
                    <ol>{idx.map((i) => renderItem(items[i], i))}</ol>
                  )}
                </section>
              );
            })}
          </div>
        ) : (
          <ol>{items.map((it, i) => renderItem(it, i))}</ol>
        )}

        {!sectioned && (
          <Button full icon={Plus} onClick={() => openPicker()}>
            Agregar ejercicio
          </Button>
        )}
        {items.length > 0 && (
          <Button
            variant="secondary"
            full
            icon={Copy}
            onClick={() => setCopyOpen(true)}
          >
            {many ? "Copiar este día (todas sus sesiones) a otro" : "Copiar este día a otro"}
          </Button>
        )}
        {day.id && (many || items.length > 0) && (
          <Button variant="ghost" full icon={X} onClick={removeSession}>
            {many ? `Quitar ${sessionName(day).toLowerCase()}` : "Vaciar este día"}
          </Button>
        )}
      </Card>

      {/* Elegir ejercicio */}
      <Sheet
        open={picker}
        onClose={() => setPicker(false)}
        title="Agregar ejercicio"
      >
        <ExerciseLibrary
          coach={!self}
          onPick={(ex) => {
            setPicker(false);
            setEditing({
              draft: { ...newDraft(ex), section: sectioned ? pickSection || "strength" : "" },
              index: null,
            });
          }}
        />
      </Sheet>

      {/* Configurar series/reps/peso/descanso */}
      <ItemSheet
        draft={editing?.draft ?? null}
        saving={save.isPending}
        sections={sectioned}
        saveLabel={
          editing?.index == null
            ? `Agregar al ${WEEKDAYS[weekday].toLowerCase()}`
            : "Guardar"
        }
        onClose={() => setEditing(null)}
        onSave={(d) => {
          const next = [...items];
          if (editing?.index == null) next.push(d);
          else next[editing.index] = { ...next[editing.index], ...d };
          save.mutate({ items: next }, {
            onSuccess: () => {
              toast(
                editing?.index == null
                  ? "Ejercicio agregado"
                  : "Cambios guardados",
              );
              setEditing(null);
            },
          });
        }}
      />

      <ExerciseDetailSheet
        ex={detail}
        editable={!self}
        onClose={() => setDetail(null)}
      />

      <Sheet
        open={copyOpen}
        onClose={() => setCopyOpen(false)}
        title="Copiar a…"
      >
        <p className="mb-3 text-[15px] text-ink-2">
          Copia todas las sesiones de este día y reemplaza lo que haya en el día elegido.
        </p>
        <div className="grid grid-cols-2 gap-2">
          {WEEKDAYS.map((name, i) =>
            i === weekday ? null : (
              <button
                key={i}
                disabled={copy.isPending}
                onClick={() => copy.mutate(i)}
                className={cx(
                  "flex h-12 items-center justify-between rounded-btn border px-3 font-semibold hover:bg-surface-2",
                  data.booked_weekdays.includes(i)
                    ? "border-purple bg-purple/10"
                    : "border-line",
                )}
              >
                {name}
                <span className="text-xs text-ink-2">
                  {dayCount(i) ? `${dayCount(i)} ej.` : ""}
                </span>
              </button>
            ),
          )}
        </div>
      </Sheet>
    </div>
  );
}

function IconBtn({
  label,
  icon: Icon,
  onClick,
  disabled,
  danger,
}: {
  label: string;
  icon: typeof Pencil;
  onClick: () => void;
  disabled?: boolean;
  danger?: boolean;
}) {
  return (
    <button
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className={cx(
        "grid size-9 place-items-center rounded-full hover:bg-surface-2 disabled:opacity-25",
        danger ? "text-danger" : "text-ink-2",
      )}
    >
      <Icon className="size-[18px]" />
    </button>
  );
}
