import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Plus, Send, Trash2 } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Field, Input, Segmented, Toggle } from "../../components/ui/Field";
import { ConfirmButton } from "../../components/ui/Layout";
import { Modal } from "../../components/ui/Modal";
import { EmptyState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { api, type Channel } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { errMsg, useToast } from "../../lib/toast-context";

const EVENTS = ["regression", "agent_run", "apply_failed", "scan_completed", "connector_sync"] as const;

export function NotificationsTab() {
  const { t } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const [editing, setEditing] = useState<Channel | "new" | null>(null);
  const q = useQuery({ queryKey: ["channels"], queryFn: api.settings.channels });
  const test = useMutation({
    mutationFn: api.settings.testChannel,
    onSuccess: () => toast.push(t("settings.channelTestOk"), "ok"),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <div>
      <div className="mb-4 flex items-center justify-between gap-4">
        <p className="text-sm text-fg-2">{t("settings.notificationsHint")}</p>
        {can("settings:write") && <Button size="sm" variant="primary" icon={<Plus className="h-4 w-4" />} onClick={() => setEditing("new")}>{t("settings.newChannel")}</Button>}
      </div>
      {q.isPending ? <LoadingBlock rows={3} /> : (q.data?.length ?? 0) === 0 ? (
        <Card><EmptyState icon={<Bell />} title={t("settings.noChannels")} /></Card>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {q.data?.map((c) => (
            <Card key={c.id} className="p-4">
              <div className="flex items-center justify-between">
                <div className="font-medium">{c.name}</div>
                <Badge tone="accent">{c.kind}</Badge>
              </div>
              <div className="mt-3 flex flex-wrap gap-1">{c.events.map((e) => <Badge key={e}>{t(`settings.event.${e}` as TKey)}</Badge>)}</div>
              {can("settings:write") && (
                <div className="mt-4 flex gap-2">
                  <Button size="xs" variant="secondary" icon={<Send className="h-3.5 w-3.5" />} loading={test.isPending && test.variables === c.id} onClick={() => test.mutate(c.id)}>{t("settings.sendTest")}</Button>
                  <Button size="xs" variant="ghost" onClick={() => setEditing(c)}>{t("common.edit")}</Button>
                  {!c.enabled && <Badge>{t("common.disabled")}</Badge>}
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
      {editing && <ChannelModal channel={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

function ChannelModal({ channel, onClose }: { channel?: Channel; onClose: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [name, setName] = useState(channel?.name ?? "");
  const [kind, setKind] = useState<Channel["kind"]>(channel?.kind ?? "slack");
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<string[]>(channel?.events ?? ["regression", "agent_run", "apply_failed"]);
  const [enabled, setEnabled] = useState(channel?.enabled ?? true);
  const save = useMutation({
    mutationFn: () => {
      const body = { name, kind, events, enabled, ...(url ? { url } : {}) };
      return channel ? api.settings.updateChannel(channel.id, body) : api.settings.createChannel({ ...body, url });
    },
    onSuccess: () => { toast.push(t("common.saved"), "ok"); qc.invalidateQueries({ queryKey: ["channels"] }); onClose(); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <Modal
      open
      onClose={onClose}
      title={channel ? channel.name : t("settings.newChannel")}
      footer={
        <>
          {channel && (
            <ConfirmButton className="mr-auto" variant="danger" icon={<Trash2 className="h-4 w-4" />} title={t("common.delete")} message={t("settings.deleteChannel")}
              onConfirm={async () => { await api.settings.deleteChannel(channel.id); qc.invalidateQueries({ queryKey: ["channels"] }); onClose(); }}>
              {t("common.delete")}
            </ConfirmButton>
          )}
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!name || (!channel && !url)} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("accounts.name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Segmented value={kind} onChange={setKind} options={[{ value: "slack", label: "Slack" }, { value: "teams", label: "Microsoft Teams" }, { value: "webhook", label: "Webhook" }]} />
        <Field label={t("settings.webhookUrl")} hint={channel ? t("settings.webhookKept") : t("settings.webhookHint")}><Input type="password" autoComplete="off" className="font-mono" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://hooks.slack.com/services/…" /></Field>
        <div>
          <div className="mb-2 text-xs font-medium text-fg-2">{t("settings.events")}</div>
          <div className="grid grid-cols-2 gap-2">
            {EVENTS.map((e) => (
              <label key={e} className="flex items-center gap-2 rounded-lg border border-line px-3 py-2 text-sm">
                <input type="checkbox" checked={events.includes(e)} onChange={(ev) => setEvents(ev.target.checked ? [...events, e] : events.filter((x) => x !== e))} className="accent-[rgb(var(--accent))]" />
                {t(`settings.event.${e}` as TKey)}
              </label>
            ))}
          </div>
        </div>
        <Toggle checked={enabled} onChange={setEnabled} label={t("common.enabled")} />
      </div>
    </Modal>
  );
}
