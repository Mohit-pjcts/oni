import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Item } from "../timeline";

const pretty = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));
const shortName = (n: string) => n.replace(/^mcp__oni__/, "").replace(/^mcp__/, "");

export function ItemView({ item, onAnswer }: { item: Item; onAnswer: (id: string, ok: boolean) => void }) {
  switch (item.kind) {
    case "user":
      return <div className="msg user">{item.text}</div>;
    case "assistant":
      return (
        <div className="msg assistant">
          <Markdown remarkPlugins={[remarkGfm]}>{item.text}</Markdown>
        </div>
      );
    case "thinking":
      return (
        <details className="note thinking">
          <summary>Thinking</summary>
          <p>{item.text}</p>
        </details>
      );
    case "tool":
      return (
        <details className={`note tool ${item.status}`}>
          <summary>
            <span className={`dot ${item.status}`} />
            {shortName(item.name)}
            {item.agent && <span className="chip">subagent</span>}
          </summary>
          <pre>{pretty(item.input)}</pre>
          {item.preview && <pre className="result">{item.preview}</pre>}
        </details>
      );
    case "approval":
      return (
        <div className={`approval ${item.status}`} role="group" aria-label="Approval required">
          <div className="approval-title">{item.status === "pending" ? "Needs your approval" : item.status === "approved" ? "Approved" : "Declined"}: {shortName(item.tool)}</div>
          <div className="approval-reason">{item.reason}</div>
          <pre>{pretty(item.input)}</pre>
          {item.status === "pending" && (
            <div className="approval-actions">
              <button className="primary" onClick={() => onAnswer(item.id, true)}>Approve</button>
              <button onClick={() => onAnswer(item.id, false)}>Decline</button>
            </div>
          )}
        </div>
      );
    case "taint":
      return <div className="banner taint">Untrusted content entered this turn ({item.reason}). Sending, spending and shell actions now ask first.</div>;
    case "switch":
      return <div className="banner taint">Switched from {item.from} to {item.to} ({item.reason}). Same conversation; {item.to} can use your Vault, board and calendars, but not send, spend or control the Mac.</div>;
    case "error":
      return <div className="banner error">{item.message}</div>;
  }
}
