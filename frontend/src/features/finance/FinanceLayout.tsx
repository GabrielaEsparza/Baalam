import { NavLink, Navigate, Outlet } from "react-router-dom";
import {
  ArrowDownCircle,
  ArrowUpCircle,
  BarChart3,
  Building2,
  FileBarChart,
  HandCoins,
  Landmark,
  LayoutDashboard,
  PiggyBank,
  Receipt,
  Scale,
  Settings2,
  Waves,
} from "lucide-react";
import { useMe } from "@/app/session";
import { cx } from "@/components/ui";
import { PeriodProvider } from "./ui";

export const financeNav = [
  { to: "/coach/finanzas", label: "Resumen financiero", icon: LayoutDashboard, end: true },
  { to: "/coach/finanzas/ingresos", label: "Ingresos", icon: ArrowDownCircle },
  { to: "/coach/finanzas/egresos", label: "Egresos", icon: ArrowUpCircle },
  { to: "/coach/finanzas/caja", label: "Caja y bancos", icon: Landmark },
  { to: "/coach/finanzas/cobrar", label: "Cuentas por cobrar", icon: HandCoins },
  { to: "/coach/finanzas/pagar", label: "Cuentas por pagar", icon: Receipt },
  { to: "/coach/finanzas/activos", label: "Activos y depreciación", icon: Building2 },
  { to: "/coach/finanzas/presupuestos", label: "Presupuestos", icon: PiggyBank },
  { to: "/coach/finanzas/resultados", label: "Estado de resultados", icon: FileBarChart },
  { to: "/coach/finanzas/flujo", label: "Flujo de efectivo", icon: Waves },
  { to: "/coach/finanzas/equilibrio", label: "Punto de equilibrio", icon: Scale },
  { to: "/coach/finanzas/ajustes", label: "Cierres y ajustes", icon: Settings2 },
];

/** Solo la cuenta autorizada (el backend además responde 403 a cualquier otra). */
export function RequireFinance({ children }: { children: React.ReactNode }) {
  const { data: me } = useMe();
  if (!me?.features.finance) return <Navigate to="/coach" replace />;
  return <>{children}</>;
}

export default function FinanceLayout() {
  return (
    <RequireFinance>
      <PeriodProvider>
        <div className="mb-4 flex items-center gap-2">
          <BarChart3 className="size-6 text-orchid" />
          <p className="t-label">Finanzas · administración interna</p>
        </div>
        <nav aria-label="Finanzas" className="-mx-4 mb-5 overflow-x-auto px-4 lg:mx-0 lg:px-0">
          <ul className="flex w-max gap-1.5 lg:w-auto lg:flex-wrap">
            {financeNav.map(({ to, label, icon: Icon, end }) => (
              <li key={to}>
                <NavLink
                  to={to}
                  end={end}
                  className={({ isActive }) =>
                    cx(
                      "flex h-9 items-center gap-1.5 whitespace-nowrap rounded-full border px-3 text-[13px] font-semibold transition",
                      isActive ? "border-fire-600 bg-fire-fill text-on-fire" : "border-line bg-surface text-ink-2 hover:text-ink",
                    )
                  }
                >
                  <Icon className="size-4" strokeWidth={1.75} />
                  {label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <Outlet />
        <p className="mt-10 text-center text-xs text-ink-2">
          Módulo de administración financiera interna. No es un sistema de contabilidad fiscal certificado.
        </p>
      </PeriodProvider>
    </RequireFinance>
  );
}
