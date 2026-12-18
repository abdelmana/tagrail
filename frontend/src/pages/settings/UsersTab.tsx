import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Trash2, Users } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Field, Input, Select, Toggle } from "../../components/ui/Field";
import { ConfirmButton, Th } from "../../components/ui/Layout";
import { Modal } from "../../components/ui/Modal";
import { EmptyState, ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import { api, type Role, type User } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { fmtRelative } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

export function UsersTab() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const q = useQuery({ queryKey: ["users", search], queryFn: () => api.users.list(search || undefined), placeholderData: (p) => p });
  const roles = useQuery({ queryKey: ["roles"], queryFn: api.users.roles });

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-xs">
          <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-fg-3" />
          <Input className="pl-8" placeholder={t("common.search")} value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
        {can("users:write") && <Button size="sm" variant="primary" className="ml-auto" icon={<Plus className="h-4 w-4" />} onClick={() => setEditing("new")}>{t("users.new")}</Button>}
      </div>
      <Card className="overflow-hidden">
        {q.isError ? <ErrorState error={q.error} /> : q.isPending ? <LoadingBlock rows={4} /> : q.data.users.length === 0 ? <EmptyState icon={<Users />} title={t("users.empty")} /> : (
          <table className="w-full text-sm">
            <thead className="border-b border-line bg-panel-2/40"><tr><Th>{t("users.user")}</Th><Th>{t("users.role")}</Th><Th>{t("users.provider")}</Th><Th>{t("users.lastLogin")}</Th><Th /></tr></thead>
            <tbody className="divide-y divide-line">
              {q.data.users.map((u) => (
                <tr key={u.id} className={u.is_active ? "" : "opacity-50"}>
                  <td className="px-4 py-3"><div className="font-medium">{u.full_name || u.username}</div><div className="text-2xs text-fg-3">{u.email}</div></td>
                  <td className="px-4 py-3">{u.is_superuser ? <Badge tone="violet">super admin</Badge> : u.roles.map((r) => <Badge key={r.id} tone="accent">{r.label || r.name}</Badge>)}</td>
                  <td className="px-4 py-3 text-xs text-fg-2">{u.auth_provider}</td>
                  <td className="px-4 py-3 text-xs text-fg-2">{fmtRelative(u.last_login_at, locale)}</td>
                  <td className="px-4 py-3 text-right">{can("users:write") && <Button size="xs" variant="ghost" onClick={() => setEditing(u)}>{t("common.edit")}</Button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {roles.data && (
        <div className="mt-6 grid gap-3 md:grid-cols-2 xl:grid-cols-5">
          {roles.data.roles.map((r) => (
            <Card key={r.id} className="p-4">
              <div className="font-medium">{r.label || r.name}</div>
              <p className="mt-1 text-xs text-fg-3">{r.description}</p>
              <div className="mt-2 text-2xs text-fg-3">{t("users.permissions", { n: r.permissions.length })}</div>
            </Card>
          ))}
        </div>
      )}
      {editing && <UserModal user={editing === "new" ? undefined : editing} roles={roles.data?.roles ?? []} onClose={() => setEditing(null)} />}
    </div>
  );
}

function UserModal({ user, roles, onClose }: { user?: User; roles: Role[]; onClose: () => void }) {
  const { t } = useI18n();
  const { can, user: me } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [email, setEmail] = useState(user?.email ?? "");
  const [username, setUsername] = useState(user?.username ?? "");
  const [fullName, setFullName] = useState(user?.full_name ?? "");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState(user?.roles[0]?.name ?? "viewer");
  const [active, setActive] = useState(user?.is_active ?? true);
  const save = useMutation({
    mutationFn: () =>
      user
        ? api.users.update(user.id, { email, username, full_name: fullName, is_active: active, ...(user.id !== me?.id ? { role } : {}), ...(password ? { password } : {}) })
        : api.users.create({ email, username, full_name: fullName, password, role }),
    onSuccess: () => { toast.push(t("common.saved"), "ok"); qc.invalidateQueries({ queryKey: ["users"] }); onClose(); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <Modal
      open
      onClose={onClose}
      title={user ? user.email : t("users.new")}
      footer={
        <>
          {user && can("users:delete") && user.id !== me?.id && (
            <ConfirmButton className="mr-auto" variant="danger" icon={<Trash2 className="h-4 w-4" />} title={t("users.delete")} message={t("users.deleteText", { email: user.email })}
              onConfirm={async () => { await api.users.remove(user.id); qc.invalidateQueries({ queryKey: ["users"] }); onClose(); }}>
              {t("common.delete")}
            </ConfirmButton>
          )}
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!email || !username || (!user && password.length < 8)} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </>
      }
    >
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="Email"><Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Field label={t("users.username")}><Input value={username} onChange={(e) => setUsername(e.target.value)} /></Field>
        <Field label={t("users.fullName")}><Input value={fullName} onChange={(e) => setFullName(e.target.value)} /></Field>
        <Field label={t("users.role")}>
          <Select value={role} disabled={user?.id === me?.id} onChange={(e) => setRole(e.target.value)}>
            {roles.map((r) => <option key={r.id} value={r.name}>{r.label || r.name}</option>)}
          </Select>
        </Field>
        {(!user || user.auth_provider === "local") && (
          <Field label={t("login.password")} hint={user ? t("users.passwordKeep") : t("users.passwordHint")} className="md:col-span-2"><Input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        )}
        {user && <div className="md:col-span-2"><Toggle checked={active} onChange={setActive} label={t("users.active")} disabled={user.id === me?.id} /></div>}
      </div>
    </Modal>
  );
}
