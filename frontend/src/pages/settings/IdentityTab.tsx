import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Save, Server } from "lucide-react";
import { useState, type ChangeEvent } from "react";
import { Button } from "../../components/ui/Button";
import { Card, CardHeader } from "../../components/ui/Card";
import { Field, Input, Select, Toggle } from "../../components/ui/Field";
import { ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import { api, type IdentityConfig } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { errMsg, useToast } from "../../lib/toast-context";

export function IdentityTab() {
  const q = useQuery({ queryKey: ["identity"], queryFn: api.settings.identity });
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingBlock rows={6} />;
  return <IdentityForm initial={q.data} />;
}

function IdentityForm({ initial }: { initial: IdentityConfig }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState<IdentityConfig>({ ...initial, oidc_client_secret: "", ldap_bind_password: "" });
  const set = <K extends keyof IdentityConfig>(k: K, v: IdentityConfig[K]) => setF((x) => ({ ...x, [k]: v }));
  // Only a super admin may change the identity providers (backend enforces it too).
  const ro = !(user?.is_superuser || user?.roles.some((r) => r.name === "super_admin"));
  const txt = (k: keyof IdentityConfig) => ({ value: (f[k] as string | null) ?? "", onChange: (e: ChangeEvent<HTMLInputElement>) => set(k, e.target.value as never) });
  const save = useMutation({
    mutationFn: () => api.settings.saveIdentity(f),
    onSuccess: (d) => { setF({ ...d, oidc_client_secret: "", ldap_bind_password: "" }); toast.push(t("common.saved"), "ok"); qc.invalidateQueries({ queryKey: ["providers"] }); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {ro && <p className="text-sm text-fg-3 lg:col-span-2">{t("settings.identitySuperAdminOnly")}</p>}
      <Card>
        <CardHeader icon={<KeyRound className="h-4 w-4" />} title="OpenID Connect (SSO)" subtitle={t("settings.oidcHint")} />
        <fieldset disabled={ro} className="space-y-4 p-5">
          <Toggle disabled={ro} checked={f.oidc_enabled} onChange={(v) => set("oidc_enabled", v)} label={t("common.enabled")} />
          <div className="grid gap-4 md:grid-cols-2">
            <Field label={t("settings.providerName")}><Input {...txt("oidc_provider_name")} placeholder="Okta" /></Field>
            <Field label="Issuer"><Input className="font-mono" {...txt("oidc_issuer")} placeholder="https://acme.okta.com" /></Field>
            <Field label="Client ID"><Input className="font-mono" {...txt("oidc_client_id")} /></Field>
            <Field label="Client secret" hint={initial.oidc_client_secret_set ? t("settings.secretKept") : undefined}><Input type="password" autoComplete="new-password" {...txt("oidc_client_secret")} /></Field>
            <Field label="Redirect URI" className="md:col-span-2"><Input className="font-mono" {...txt("oidc_redirect_uri")} placeholder={`${window.location.origin}/auth/callback`} /></Field>
            <Field label="Scopes" hint={t("settings.scopesHint")}><Input className="font-mono" {...txt("oidc_scopes")} placeholder="openid email profile" /></Field>
            <Field label={t("settings.roleClaim")}><Input className="font-mono" {...txt("oidc_role_claim")} /></Field>
            <Field label={t("settings.defaultRole")}>
              <Select value={f.oidc_default_role ?? "viewer"} onChange={(e) => set("oidc_default_role", e.target.value)}>
                <option value="viewer">viewer</option><option value="auditor">auditor</option><option value="operator">operator</option>
              </Select>
            </Field>
            <Field label={t("settings.adminGroup")}><Input {...txt("oidc_admin_group")} /></Field>
            <Field label={t("settings.operatorGroup")}><Input {...txt("oidc_operator_group")} /></Field>
            <Field label={t("settings.auditorGroup")}><Input {...txt("oidc_auditor_group")} /></Field>
          </div>
        </fieldset>
      </Card>
      <Card>
        <CardHeader icon={<Server className="h-4 w-4" />} title="LDAP / Active Directory" subtitle={t("settings.ldapHint")} />
        <fieldset disabled={ro} className="space-y-4 p-5">
          <Toggle disabled={ro} checked={f.ldap_enabled} onChange={(v) => set("ldap_enabled", v)} label={t("common.enabled")} />
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="URL" className="md:col-span-2"><Input className="font-mono" {...txt("ldap_url")} placeholder="ldaps://ldap.acme.com:636" /></Field>
            <Field label="Bind DN"><Input className="font-mono" {...txt("ldap_bind_dn")} /></Field>
            <Field label="Bind password" hint={initial.ldap_bind_password_set ? t("settings.secretKept") : undefined}><Input type="password" autoComplete="new-password" {...txt("ldap_bind_password")} /></Field>
            <Field label="Base DN"><Input className="font-mono" {...txt("ldap_base_dn")} /></Field>
            <Field label={t("settings.userFilter")}><Input className="font-mono" {...txt("ldap_user_filter")} /></Field>
            <Field label="Group base DN" className="md:col-span-2"><Input className="font-mono" {...txt("ldap_group_base_dn")} /></Field>
            <Field label={t("settings.adminGroup")}><Input {...txt("ldap_admin_group")} /></Field>
            <Field label={t("settings.operatorGroup")}><Input {...txt("ldap_operator_group")} /></Field>
            <Field label={t("settings.auditorGroup")}><Input {...txt("ldap_auditor_group")} /></Field>
          </div>
        </fieldset>
      </Card>
      {!ro && <div><Button variant="primary" icon={<Save className="h-4 w-4" />} loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button></div>}
    </div>
  );
}
