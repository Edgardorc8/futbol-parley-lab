import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import type { CalendarDateInfo } from "../../types/centro";
import { todayIsoDate } from "../../utils/format";

const MONTHS = [
  "Enero",
  "Febrero",
  "Marzo",
  "Abril",
  "Mayo",
  "Junio",
  "Julio",
  "Agosto",
  "Septiembre",
  "Octubre",
  "Noviembre",
  "Diciembre",
] as const;

const DAYS_HEADER = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"] as const;

export interface CalendarCardProps {
  selectedDate: string;
  calendarDays: Record<string, CalendarDateInfo>;
  onSelectDate: (iso: string) => void;
}

export function CalendarCard({
  selectedDate,
  calendarDays,
  onSelectDate,
}: CalendarCardProps) {
  const today = todayIsoDate();
  const [viewYear, setViewYear] = useState<number>(() => Number(selectedDate.slice(0, 4)) || new Date().getFullYear());
  const [viewMonth, setViewMonth] = useState<number>(() => (Number(selectedDate.slice(5, 7)) || 1) - 1);

  useEffect(() => {
    const y = Number(selectedDate.slice(0, 4));
    const m = Number(selectedDate.slice(5, 7)) - 1;
    if (Number.isFinite(y) && Number.isFinite(m) && m >= 0 && m <= 11) {
      setViewYear(y);
      setViewMonth(m);
    }
  }, [selectedDate]);

  const firstDow = (new Date(viewYear, viewMonth, 1).getDay() + 6) % 7;
  const totalDays = new Date(viewYear, viewMonth + 1, 0).getDate();

  const shiftMonth = (delta: number) => {
    let nextM = viewMonth + delta;
    let nextY = viewYear;
    if (nextM < 0) {
      nextM = 11;
      nextY -= 1;
    } else if (nextM > 11) {
      nextM = 0;
      nextY += 1;
    }
    setViewMonth(nextM);
    setViewYear(nextY);
  };

  return (
    <Card padding="none">
      <div className="card-header">
        <Button
          variant="ghost"
          size="sm"
          aria-label="Mes anterior"
          onClick={() => shiftMonth(-1)}
        >
          <IconChevronLeft size={16} stroke={2} aria-hidden="true" />
        </Button>
        <div className="team-cell">
          <span className="card-title">
            {MONTHS[viewMonth]} {viewYear}
          </span>
        </div>
        <Button
          variant="ghost"
          size="sm"
          aria-label="Mes siguiente"
          onClick={() => shiftMonth(1)}
        >
          <IconChevronRight size={16} stroke={2} aria-hidden="true" />
        </Button>
      </div>

      <div className="card-pad-sm">
        <div className="cal-grid">
          {DAYS_HEADER.map((dow) => (
            <div key={dow} className="cal-dow">
              {dow}
            </div>
          ))}
          {Array.from({ length: firstDow }, (_, idx) => (
            <div key={`pad-${idx}`} aria-hidden="true" />
          ))}
          {Array.from({ length: totalDays }, (_, idx) => {
            const dayNum = idx + 1;
            const iso = `${viewYear}-${String(viewMonth + 1).padStart(2, "0")}-${String(dayNum).padStart(2, "0")}`;
            const info = calendarDays[iso];
            const dotClass = info
              ? info.ganadas + info.perdidas > 0
                ? info.beneficio_u >= 0
                  ? "cal-dot-ok"
                  : "cal-dot-bad"
                : "cal-dot-info"
              : null;

            return (
              <button
                key={iso}
                type="button"
                className={`cal-day-btn ${selectedDate === iso ? "is-selected" : ""} ${
                  today === iso ? "is-today" : ""
                }`}
                aria-label={`Ver jornada ${iso}`}
                onClick={() => onSelectDate(iso)}
              >
                <span>{dayNum}</span>
                {dotClass ? <span className={`cal-dot ${dotClass}`} aria-hidden="true" /> : null}
              </button>
            );
          })}
        </div>
      </div>
    </Card>
  );
}
