import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api, unwrap } from "@/api/client";
import type { MemberRoutine, RoutineDay, RoutineItem, RoutineMember } from "@/api/types";
import type { ItemDraft } from "./ExerciseSheets";

export const routineKey = (memberId: number) => ["coach", "routine", memberId] as const;

export function useRoutineMembers() {
  return useQuery({
    queryKey: ["coach", "routine-members"],
    queryFn: async () => (await unwrap(api.GET("/api/coach/routines"))) as unknown as RoutineMember[],
  });
}

export function useMemberRoutine(memberId: number) {
  return useQuery({
    queryKey: routineKey(memberId),
    queryFn: async () =>
      (await unwrap(api.GET("/api/coach/routines/{member_id}", { params: { path: { member_id: memberId } } }))) as unknown as MemberRoutine,
  });
}

type ItemLike = Pick<RoutineItem, "sets" | "reps" | "duration_s" | "target_weight_kg" | "rest_s" | "notes"> &
  Partial<Pick<RoutineItem, "reps_max" | "superset_group" | "section">> & {
  exercise: { id: number };
};

const toIn = (i: ItemLike) => ({
  exercise_id: i.exercise.id,
  sets: i.sets,
  reps: i.reps,
  reps_max: i.reps_max ?? null,
  duration_s: i.duration_s,
  target_weight_kg: i.target_weight_kg,
  rest_s: i.rest_s,
  superset_group: i.superset_group ?? "",
  notes: i.notes ?? "",
  section: i.section ?? "",
});

/** Guarda una sesión (`slot` 1–3) de un día. Sin ejercicios ni nombre, la sesión se borra. */
export async function putDay(
  qc: QueryClient,
  memberId: number,
  weekday: number,
  slot: number,
  day: { label: string; focus: string; sectioned?: boolean; items: ItemLike[] },
) {
  const saved = (await unwrap(
    api.PUT("/api/coach/routines/{member_id}/days/{weekday}", {
      params: { path: { member_id: memberId, weekday }, query: { slot } },
      body: { label: day.label, focus: day.focus, sectioned: !!day.sectioned, items: day.items.map(toIn) } as never,
    }),
  )) as unknown as RoutineDay;
  qc.setQueryData<MemberRoutine>(routineKey(memberId), (old) => {
    if (!old) return old;
    const key = String(weekday);
    const rest = (old.days[key] ?? []).filter((d) => d.slot !== slot);
    const keep = saved.items.length || saved.label || saved.focus;
    const list = (keep ? [...rest, saved] : rest).sort((a, b) => a.slot - b.slot);
    const days = { ...old.days };
    if (list.length) days[key] = list;
    else delete days[key];
    return { ...old, days };
  });
  qc.invalidateQueries({ queryKey: ["coach", "routine-members"] });
  return saved;
}

/** Agrega un ejercicio al final de la primera sesión de un día (lee la rutina actual primero). */
export function useAppendToDay() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ memberId, weekday, draft }: { memberId: number; weekday: number; draft: ItemDraft }) => {
      const r = await qc.fetchQuery({
        queryKey: routineKey(memberId),
        queryFn: async () =>
          (await unwrap(api.GET("/api/coach/routines/{member_id}", { params: { path: { member_id: memberId } } }))) as unknown as MemberRoutine,
      });
      const day = r.days[String(weekday)]?.[0] ?? { slot: 1, label: "", focus: "", sectioned: false, items: [] };
      return putDay(qc, memberId, weekday, day.slot, { ...day, items: [...day.items, draft] });
    },
  });
}
