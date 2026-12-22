// The board. Oni and its background jobs write to it too, so it looks again every few seconds, except while you are holding
// something: a card, a form, a question.
import { useState } from "react";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Confirm } from "@/components/ui/Dialog";
import { Page } from "@/components/ui/Page";
import { Refresh, Shown, plainError } from "@/components/ui/State";
import { createBoardTask, deleteBoardTask, fetchBoardTasks, updateBoardTask, type BoardColumnId, type BoardTask } from "@/lib/api";
import { usePanelData } from "@/lib/panel";
import { BoardCard, COLUMNS, type CardActions } from "./BoardCard";
import { TaskForm } from "./TaskForm";
import { place, useBoardDrag, type DropTarget } from "./useBoardDrag";

const LOOK_AGAIN_MS = 4000;

export default function KanbanBoard() {
  const [form, setForm] = useState<BoardTask | "new" | null>(null), [deleting, setDeleting] = useState<BoardTask | null>(null);
  const [column, setColumn] = useState<BoardColumnId>("todo");  // on a phone one column shows at a time
  const [problem, setProblem] = useState<string | null>(null), [saving, setSaving] = useState(0);
  const { drag, start } = useBoardDrag();
  const panel = usePanelData<BoardTask[]>(fetchBoardTasks, { every: LOOK_AGAIN_MS, hold: !!(drag || form || deleting || saving) });

  /** The card moves at once. If Oni did not take it, it goes back and says so. */
  const move = (id: string, target: DropTarget, position?: number) => {
    const task = panel.data?.find((t) => t.id === id);
    if (!task) return;
    setProblem(null); setSaving((n) => n + 1);
    panel.set((all) => place(all, id, target));
    updateBoardTask(task.ref, { column: target.column, ...(position === undefined ? {} : { position }) })
      .catch((e: unknown) => { setProblem(`“${task.title}” wasn't moved. ${plainError((e as Error).message)}`); void panel.reload(); })
      .finally(() => setSaving((n) => n - 1));
  };
  const actions: CardActions = { onEdit: setForm, onDelete: setDeleting, onPointerDown: (e, id) => start(e, id, (task, target) => move(task, target, target.index)), onMove: (t, to) => move(t.id, { column: to, index: Infinity }) };
  const held = drag && panel.data?.find((t) => t.id === drag.id);
  const open = panel.data?.filter((t) => t.column !== "done").length ?? 0;

  return (
    <Page title="Board" fill line={panel.data && (open === 0 ? "Nothing open." : `${open} ${open === 1 ? "task" : "tasks"} open.`)}
          actions={<><Button kind="solid" onClick={() => setForm("new")}><Plus aria-hidden />Add task</Button><Refresh panel={panel} /></>}>
      {problem && <div className="notice mb-4" role="alert"><p>{problem}</p><Button onClick={() => setProblem(null)}>OK</Button></div>}
      <Shown panel={panel} what="The board" rows={4} height="9rem">{(tasks) => (
        <>
          <div className="board-switch" role="tablist" aria-label="Column">
            {COLUMNS.map((c) => <button key={c.id} type="button" role="tab" className="tab" aria-selected={column === c.id} aria-controls={`column-${c.id}`} onClick={() => setColumn(c.id)}><span>{c.title}</span><small>{tasks.filter((t) => t.column === c.id).length}</small></button>)}
          </div>
          <div className="board">
            {COLUMNS.map((c) => {
              const cards = tasks.filter((t) => t.column === c.id && t.id !== drag?.id), at = drag?.target?.column === c.id ? Math.min(drag.target.index, cards.length) : -1;
              const gap = drag && at >= 0 && <div key="gap" className="task-gap" style={{ height: drag.height }} />;
              return (
                <section key={c.id} id={`column-${c.id}`} className="board-column" data-column={c.id} data-open={column === c.id || undefined} aria-label={c.title}>
                  <h2>{c.title}<small>{tasks.filter((t) => t.column === c.id).length}</small></h2>
                  <div className="board-cards">
                    {cards.map((t, i) => [i === at && gap, <BoardCard key={t.id} task={t} actions={actions} />])}
                    {at === cards.length && gap}
                    {!cards.length && at < 0 && <p className="muted">{c.empty}</p>}
                  </div>
                </section>
              );
            })}
          </div>
        </>
      )}</Shown>
      {drag && held && <BoardCard task={held} floating={{ width: drag.width, transform: `translate(${drag.x}px, ${drag.y}px)` }} />}

      {form && (
        <TaskForm title={form === "new" ? "Add task" : `Edit ${form.ref}`} yes={form === "new" ? "Add task" : "Save task"} onClose={() => setForm(null)}
                  initial={form === "new" ? { title: "", description: "", priority: "medium" } : { title: form.title, description: form.description, priority: form.priority }}
                  onSubmit={async (v) => {
                    if (form === "new") { const made = await createBoardTask({ column: "todo", ...v }); panel.set((all) => [...all, made]); }
                    else { const saved = await updateBoardTask(form.ref, v); panel.set((all) => all.map((t) => (t.id === saved.id ? saved : t))); }
                  }} />
      )}
      {deleting && (
        <Confirm title={`Delete ${deleting.ref}?`} yes="Delete task" onClose={() => setDeleting(null)} onYes={async () => { await deleteBoardTask(deleting.ref); panel.set((all) => all.filter((t) => t.id !== deleting.id)); }}>
          “{deleting.title}” is deleted for good.
        </Confirm>
      )}
    </Page>
  );
}
