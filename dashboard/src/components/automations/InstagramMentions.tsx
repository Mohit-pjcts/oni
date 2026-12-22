import { useState } from "react";
import { Switch } from "@/components/ui/Field";
import { Shown, plainError } from "@/components/ui/State";
import { oni } from "@/lib/api";
import { usePanelData } from "@/lib/panel";
import { dayTime } from "@/lib/relativeTime";

export function InstagramMentions() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const panel = usePanelData(() => oni.mentions(), { every: 15_000, hold: busy });
  const change = async (enabled: boolean) => {
    setBusy(true);
    setError("");
    try {
      const next = await oni.setMentions(enabled);
      panel.set(() => next);
    } catch (e) {
      setError(plainError((e as Error).message));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="page-section" aria-labelledby="mention-title">
      <h2 id="mention-title">Instagram mentions</h2>
      <Shown panel={panel} what="Instagram replies" rows={1} height="8rem">{(data) => (
        <div className="card automation">
          <div className="automation-head">
            <h3>Reply in direct and group chats</h3>
            <Switch aria-label="Reply to Instagram mentions" disabled={busy} checked={data.enabled}
                    label={data.enabled ? "On" : "Off"} onChange={() => void change(!data.enabled)} />
          </div>
          <p className="muted">{data.status}</p>
          {error && <p role="alert" className="text-alarm">{error}</p>}
          <p>Anyone who mentions the account can get a reply. Keep the inbox open in Brave.
            Oni checks about every 30 seconds and uses up to 12 messages from that chat.
            Daily limits are {data.per_chat} replies per chat and {data.per_day} overall.</p>
          {data.recent.length > 0 && <table className="runs"><caption>Recent replies</caption>
            <tbody>{data.recent.map((r) => <tr key={r.at}>
              <th scope="row"><time dateTime={r.at}>{dayTime(r.at)}</time></th>
              <td><span className="badge" data-tone={r.status === "sent" ? undefined : "bad"}>{r.status}</span></td>
              <td className="entry-text">{r.reply || "No reply sent"}</td>
            </tr>)}</tbody></table>}
        </div>
      )}</Shown>
    </section>
  );
}
