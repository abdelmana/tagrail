import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookmarkCheck, Cable, CalendarClock, ShieldOff, FileSearch, FlaskConical, Plus, Sparkles, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Field, Input, Segmented, Select, Textarea, Toggle } from "../../components/ui/Field";
import { ConfirmButton } from "../../components/ui/Layout";
import { Modal } from "../../components/ui/Modal";
import { EmptyState, LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import { api, type Connector, type ConnectorAuthInput, type ConnectorInput, type Taxonomy } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { CRON_PRESETS } from "../../lib/cron";
import { fmtDate, fmtRelative } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

export function ConnectorsTab({ taxonomy }: { taxonomy?: Taxonomy }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [editing, setEditing] = useState<Connector | "new" | null>(null);
  const q = useQuery({ queryKey: ["connectors"], queryFn: api.taxonomy.connectors });
  // A sync never writes values: it opens a draft import where the AI analyses the data and the reviewer decides.
  const sync = useMutation({
    mutationFn: (id: string) => api.taxonomy.syncConnector(id),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["connectors"] });
      qc.invalidateQueries({ queryKey: ["value-imports"] });
      if (!r.ok) {
        toast.push(r.error, "bad");
        return;
      }
      if (r.reused) toast.push(t("connectors.reusedDraft"), "ok");
      navigate(`/app/taxonomy/imports/${r.import_id}`);
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  return (
    <div>
      <div className="mb-4 flex items-center justify-between gap-4">
        <p className="max-w-2xl text-sm text-fg-2">{t("connectors.intro")}</p>
        {can("taxonomy:write") && <Button size="sm" variant="primary" icon={<Plus className="h-4 w-4" />} onClick={() => setEditing("new")}>{t("connectors.new")}</Button>}
      </div>
      {q.isPending ? <LoadingBlock rows={3} /> : (q.data?.length ?? 0) === 0 ? (
        <Card><EmptyState icon={<Cable />} title={t("connectors.empty")} description={t("connectors.emptyText")} /></Card>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {q.data?.map((c) => (
            <Card key={c.id} className={cn("p-4", c.enabled && c.last_status === "failed" ? "border-bad/50" : c.draft_id ? "border-warn/50" : "")}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="font-medium">{c.name}</div>
                  <div className="mt-0.5 truncate font-mono text-2xs text-fg-3">{c.url}</div>
                </div>
                <Badge tone="accent" className="font-mono">→ {c.dimension_key}</Badge>
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                <Badge tone={c.last_status === "success" || c.last_status === "up_to_date" ? "ok" : c.last_status === "failed" ? "bad" : c.last_status === "draft" ? "warn" : "neutral"} dot>
                  {c.last_status ? t(`connectors.status.${c.last_status}`) : t("connectors.never")}
                </Badge>
                {c.last_sync_at && <span className="text-fg-3">{fmtRelative(c.last_sync_at, locale)}</span>}
                {c.mapping_saved && (
                  <span title={t("connectors.mappingSavedHint")} className="inline-flex items-center gap-1 text-fg-3">
                    <BookmarkCheck className="h-3 w-3" /> {t("connectors.mappingSaved")}
                  </span>
                )}
                {!c.verify_tls && <Badge tone="warn"><ShieldOff className="mr-1 inline h-3 w-3" />{t("connectors.tlsOff")}</Badge>}
                {!c.enabled && <Badge>{t("common.disabled")}</Badge>}
                {c.enabled && c.schedule_cron && (
                  <span title={c.schedule_cron} className="inline-flex items-center gap-1 text-fg-3">
                    <CalendarClock className="h-3 w-3" />
                    {c.next_run_at ? t("connectors.nextRun", { when: fmtDate(c.next_run_at, locale) }) : <span className="font-mono">{c.schedule_cron}</span>}
                  </span>
                )}
              </div>
              {c.last_status === "failed" && c.last_message && <p className="mt-2 text-2xs text-bad">{c.last_message}</p>}
              {can("taxonomy:write") && (
                <div className="mt-4 flex flex-wrap gap-2">
                  <Button size="xs" variant="secondary" icon={<Sparkles className="h-3.5 w-3.5" />} loading={sync.isPending && sync.variables === c.id} disabled={!c.enabled} onClick={() => sync.mutate(c.id)}>{t("connectors.sync")}</Button>
                  {c.draft_id && <Button size="xs" variant="primary" icon={<FileSearch className="h-3.5 w-3.5" />} onClick={() => navigate(`/app/taxonomy/imports/${c.draft_id}`)}>{t("connectors.reviewDraft")}</Button>}
                  <Button size="xs" variant="ghost" onClick={() => setEditing(c)}>{t("common.edit")}</Button>
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
      {editing && <ConnectorModal connector={editing === "new" ? undefined : editing} taxonomy={taxonomy} onClose={() => setEditing(null)} />}
    </div>
  );
}

function ConnectorModal({ connector, taxonomy, onClose }: { connector?: Connector; taxonomy?: Taxonomy; onClose: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [form, setForm] = useState<ConnectorInput>({
    name: connector?.name ?? "", dimension_id: connector?.dimension_id ?? taxonomy?.dimensions[0]?.id ?? "", url: connector?.url ?? "",
    items_path: connector?.items_path ?? "", value_field: connector?.value_field ?? "value", label_field: connector?.label_field ?? "",
    parent_field: connector?.parent_field ?? "", enabled: connector?.enabled ?? true,
    verify_tls: connector?.verify_tls ?? true, method: connector?.method ?? "GET", body: connector?.body ?? "",
    schedule_cron: connector?.schedule_cron ?? "",
  });
  const [auth, setAuth] = useState<ConnectorAuthInput>({
    kind: connector?.auth.kind ?? "none", token_url: connector?.auth.token_url ?? "", client_id: connector?.auth.client_id ?? "",
    scope: connector?.auth.scope ?? "", client_auth: connector?.auth.client_auth ?? "basic", client_secret: "",
  });
  const setA = <K extends keyof ConnectorAuthInput>(k: K, v: ConnectorAuthInput[K]) => setAuth((a) => ({ ...a, [k]: v }));
  const [headers, setHeaders] = useState("");
  const set = <K extends keyof ConnectorInput>(k: K, v: ConnectorInput[K]) => setForm((f) => ({ ...f, [k]: v }));

  const parseHeaders = (): Record<string, string> | null | undefined => {
    if (!headers.trim()) return undefined;
    const h = JSON.parse(headers) as unknown;
    if (!h || typeof h !== "object" || Array.isArray(h)) throw new Error(t("connectors.headersInvalid"));
    return h as Record<string, string>;
  };

  // Secrets typed in the form are sent once; an empty secret field keeps the stored one.
  const payload = (): ConnectorInput => ({ ...form, headers: parseHeaders(), auth: { ...auth, client_secret: auth.client_secret || null } });
  const save = useMutation({
    mutationFn: async () => {
      const body = payload();
      const saved = connector ? await api.taxonomy.updateConnector(connector.id, body) : await api.taxonomy.createConnector(body);
      return saved;
    },
    onSuccess: () => {
      toast.push(t("common.saved"), "ok");
      qc.invalidateQueries({ queryKey: ["connectors"] });
      onClose();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  // The server tests the stored settings: save the form first so the test matches what is on screen.
  const test = useMutation({
    mutationFn: async () => {
      await api.taxonomy.updateConnector(connector!.id, payload());
      setHeaders("");
      setA("client_secret", "");
      qc.invalidateQueries({ queryKey: ["connectors"] });
      return api.taxonomy.testConnector(connector!.id);
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={connector ? connector.name : t("connectors.new")}
      subtitle={t("connectors.modalHint")}
      footer={
        <>
          {connector && (
            <ConfirmButton
              className="mr-auto"
              variant="danger"
              icon={<Trash2 className="h-4 w-4" />}
              title={t("connectors.delete")}
              message={t("connectors.deleteText")}
              onConfirm={async () => {
                await api.taxonomy.deleteConnector(connector.id);
                qc.invalidateQueries({ queryKey: ["connectors"] });
                onClose();
              }}
            >
              {t("common.delete")}
            </ConfirmButton>
          )}
          {connector && <Button variant="secondary" icon={<FlaskConical className="h-4 w-4" />} loading={test.isPending} onClick={() => test.mutate()}>{t("connectors.test")}</Button>}
          <Button variant="primary" loading={save.isPending} disabled={!form.name || !form.url || !form.dimension_id} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </>
      }
    >
      <div className="grid gap-4 md:grid-cols-2">
        <Field label={t("connectors.name")}><Input value={form.name} onChange={(e) => set("name", e.target.value)} /></Field>
        <Field label={t("connectors.dimension")}>
          <Select value={form.dimension_id} onChange={(e) => set("dimension_id", e.target.value)}>
            {taxonomy?.dimensions.map((d) => <option key={d.id} value={d.id}>{d.key}</option>)}
          </Select>
        </Field>
        <Field label="URL" hint={t("connectors.urlHint")} className="md:col-span-2"><Input className="font-mono" value={form.url} onChange={(e) => set("url", e.target.value)} placeholder="https://cmdb.example.com/api/applications" /></Field>
        <Field label={t("connectors.method")} className="md:col-span-2">
          <Segmented value={form.method} onChange={(v) => set("method", v)} options={[{ value: "GET", label: "GET" }, { value: "POST", label: "POST" }]} />
        </Field>
        {form.method === "POST" && (
          <Field label={t("connectors.body")} hint={t("connectors.bodyHint")} className="md:col-span-2">
            <Textarea className="min-h-[140px] font-mono text-xs" value={form.body ?? ""} onChange={(e) => set("body", e.target.value)}
              placeholder='{"query": "{ allFactSheets { edges { node { id displayName } } } }", "variables": {}}' spellCheck={false} />
          </Field>
        )}
        <div className="space-y-4 rounded-xl border border-line p-3 md:col-span-2">
          <Field label={t("connectors.auth")}>
            <Segmented value={auth.kind} onChange={(v) => setA("kind", v)}
              options={[{ value: "none", label: t("connectors.authNone") }, { value: "oauth_client_credentials", label: t("connectors.authOauth") }]} />
          </Field>
          {auth.kind === "oauth_client_credentials" && (
            <div className="grid gap-4 md:grid-cols-2">
              <Field label={t("connectors.tokenUrl")} className="md:col-span-2">
                <Input className="font-mono" value={auth.token_url ?? ""} onChange={(e) => setA("token_url", e.target.value)} placeholder="https://auth.example.com/oauth2/token" />
              </Field>
              <Field label={t("connectors.clientId")}><Input className="font-mono" autoComplete="off" value={auth.client_id ?? ""} onChange={(e) => setA("client_id", e.target.value)} /></Field>
              <Field label={t("connectors.clientSecret")} hint={connector?.auth.has_secret ? t("connectors.secretKept") : t("connectors.headersHint")}>
                <Input type="password" autoComplete="new-password" value={auth.client_secret ?? ""} onChange={(e) => setA("client_secret", e.target.value)} />
              </Field>
              <Field label={t("connectors.scope")}><Input className="font-mono" value={auth.scope ?? ""} onChange={(e) => setA("scope", e.target.value)} /></Field>
              <Field label={t("connectors.clientAuth")}>
                <Segmented value={auth.client_auth} onChange={(v) => setA("client_auth", v)}
                  options={[{ value: "basic", label: t("connectors.clientAuthBasic") }, { value: "body", label: t("connectors.clientAuthBody") }]} />
              </Field>
              <p className="text-xs text-fg-3 md:col-span-2">{t("connectors.oauthHint")}</p>
            </div>
          )}
        </div>
        <Field label={t("connectors.headers")} hint={connector?.has_headers ? t("connectors.headersKept") : t("connectors.headersHint")} className="md:col-span-2">
          <Textarea className="min-h-[60px] font-mono text-xs" value={headers} onChange={(e) => setHeaders(e.target.value)} placeholder='{"X-Api-Key": "…"}' />
        </Field>
        <Field label={t("connectors.itemsPath")} hint={t("connectors.itemsPathHint")} className="md:col-span-2"><Input className="font-mono" autoComplete="off" value={form.items_path} onChange={(e) => set("items_path", e.target.value)} placeholder="data.items" /></Field>
        <details className="rounded-xl border border-line p-3 md:col-span-2">
          <summary className="cursor-pointer text-sm text-fg-2">{t("connectors.fieldsTitle")}</summary>
          <p className="mt-2 text-xs text-fg-3">{t("connectors.fieldsHint")}</p>
          <div className="mt-3 grid gap-4 md:grid-cols-3">
            <Field label={t("connectors.valueField")}><Input className="font-mono" value={form.value_field} onChange={(e) => set("value_field", e.target.value)} /></Field>
            <Field label={t("connectors.labelField")}><Input className="font-mono" value={form.label_field ?? ""} onChange={(e) => set("label_field", e.target.value)} /></Field>
            <Field label={t("connectors.parentField")}><Input className="font-mono" value={form.parent_field ?? ""} onChange={(e) => set("parent_field", e.target.value)} /></Field>
          </div>
        </details>
        <Field label={t("connectors.schedule")} hint={t("connectors.scheduleHint")} className="md:col-span-2">
          <div className="mb-2 flex flex-wrap gap-1.5">
            {CRON_PRESETS.map((p) => (
              <button key={p.key} type="button" onClick={() => set("schedule_cron", p.cron)} className={cn("rounded-md border px-2 py-1 text-2xs", (form.schedule_cron ?? "") === p.cron ? "border-accent/60 text-accent" : "border-line text-fg-3 hover:text-fg")}>
                {t(p.key)}
              </button>
            ))}
          </div>
          <Input className="font-mono" value={form.schedule_cron ?? ""} onChange={(e) => set("schedule_cron", e.target.value)} placeholder="0 6 * * *" />
        </Field>
        <div className="md:col-span-2"><Toggle checked={form.enabled} onChange={(v) => set("enabled", v)} label={t("common.enabled")} /></div>
        <div className="md:col-span-2">
          <Toggle checked={form.verify_tls} onChange={(v) => set("verify_tls", v)} label={t("connectors.verifyTls")} />
          <p className={form.verify_tls ? "mt-1 text-xs text-fg-3" : "mt-1 text-xs text-warn"}>{form.verify_tls ? t("connectors.verifyTlsHint") : t("connectors.verifyTlsOffWarn")}</p>
        </div>
      </div>
      {test.data && (
        <div className="mt-5 rounded-xl border border-line bg-panel-2/40 p-4 text-xs">
          {test.data.ok ? (
            <>
              <div className="mb-2 text-ok">{t("connectors.testOk", { n: test.data.tables.length })}</div>
              <ul className="space-y-2">
                {test.data.tables.map((tb) => (
                  <li key={tb.name}>
                    <span className="font-mono text-fg">{t("connectors.testTable", { name: tb.name, rows: tb.rows })}</span>
                    <div className="mt-1 flex flex-wrap gap-1">{tb.columns.map((c) => <Badge key={c} className="font-mono">{c}</Badge>)}</div>
                  </li>
                ))}
              </ul>
            </>
          ) : <div className="text-bad">{test.data.error}</div>}
        </div>
      )}
    </Modal>
  );
}
