import type { CSSProperties, PointerEvent } from "react";
import { ArrowRight, Ellipsis, Pencil, Trash2 } from "lucide-react";
import { Menu } from "@/components/ui/Menu";
import type { BoardColumnId, BoardPriority, BoardTask } from "@/lib/api";
import { relativeTime } from "@/lib/relativeTime";

export const COLUMNS: { id: BoardColumnId; title: string; empty: string }[] = [
  { id: "todo", title: "To do", empty: "Nothing to do. Add a task, or ask Oni to." },
  { id: "in-progress", title: "In progress", empty: "Nothing under way." },
  { id: "in-review", title: "In review", empty: "Nothing for you to check." },
  { id: "done", title: "Done", empty: "Nothing finished yet." },
];
export const PRIORITY: Record<BoardPriority, string> = { high: "High", medium: "Medium", low: "Low" };

export interface CardActions { onMove: (task: BoardTask, to: BoardColumnId) => void; onEdit: (task: BoardTask) => void; onDelete: (task: BoardTask) => void; onPointerDown: (e: PointerEvent<HTMLElement>, id: string) => void }

export function BoardCard({ task, actions, floating }: { task: BoardTask; actions?: CardActions; floating?: CSSProperties }) {
  return (
    <article className="task" data-task={floating ? undefined : task.id} data-floating={floating ? true : undefined} style={floating} aria-label={task.title} onPointerDown={actions && ((e) => actions.onPointerDown(e, task.id))}>
      <div className="task-head">
        <h3>{task.title}</h3>
        {actions && (
          <Menu label={`${task.title}: options`} trigger={(t) => <button type="button" className="icon-button" aria-label={`Move, edit or delete ${task.title}`} title="Move, edit or delete" {...t}><Ellipsis aria-hidden /></button>}
                items={[
                  { key: "edit", label: "Edit", icon: <Pencil aria-hidden />, onSelect: () => actions.onEdit(task) },
                  ...COLUMNS.filter((c) => c.id !== task.column).map((c, i) => ({ key: c.id, label: `Move to ${c.title}`, icon: <ArrowRight aria-hidden />, ruleAbove: i === 0, onSelect: () => actions.onMove(task, c.id) })),
                  { key: "delete", label: "Delete", icon: <Trash2 aria-hidden />, danger: true, ruleAbove: true, onSelect: () => actions.onDelete(task) },
                ]} />
        )}
      </div>
      {task.description && <p className="task-text">{task.description}</p>}
      <p className="task-facts">
        <span className="priority" data-priority={task.priority} title={`${PRIORITY[task.priority]} priority`}><i aria-hidden /><i aria-hidden /><i aria-hidden /><span className={task.priority === "high" ? "" : "sr-only"}>{PRIORITY[task.priority]}</span></span>
        <span>{task.ref}</span>{task.space && <span>{task.space}</span>}<time dateTime={task.updated_at}>{relativeTime(task.updated_at)}</time>
      </p>
    </article>
  );
}
