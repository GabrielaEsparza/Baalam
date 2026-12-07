import { Dumbbell, Flame, HeartPulse, PersonStanding } from "lucide-react";
import type { Section } from "@/api/types";

/** Secciones opcionales de una sesión, en el orden en que se hacen. */
export const SECTIONS: { value: Section; label: string; icon: typeof Dumbbell }[] = [
  { value: "warmup", label: "Calentamiento", icon: Flame },
  { value: "strength", label: "Pesas", icon: Dumbbell },
  { value: "cardio", label: "Cardio", icon: HeartPulse },
  { value: "stretch", label: "Estiramiento", icon: PersonStanding },
];

/** Sin sección cuenta como pesas (igual que en el backend). */
export const sectionOf = (s: Section | "" | undefined): Section => s || "strength";

export const MAX_SESSIONS = 3;

/** "Sesión 2", o su nombre si el coach le puso uno. */
export const sessionName = (d: { slot: number; label: string }, many = true) =>
  d.label || (many ? `Sesión ${d.slot}` : "Entrenamiento");
