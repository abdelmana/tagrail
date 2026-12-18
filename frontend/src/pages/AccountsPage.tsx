import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Copy, PlugZap, Plus, Radar, ShieldCheck, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useScanCenter } from "../components/scan/useScanCenter";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { Field, Input, Segmented, Select, Toggle } from "../components/ui/Field";
import { ConfirmButton, PageHeader, Th } from "../components/ui/Layout";
import { Modal } from "../components/ui/Modal";
import { EmptyState, ErrorState, LoadingBlock } from "../components/ui/States";
import { useI18n } from "../i18n";
import { api, type Account, type AccountInput } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { cn } from "../lib/cn";
import { fmtRelative } from "../lib/format";
import { errMsg, useToast } from "../lib/toast-context";

// The Resource Groups Tagging API also needs each service's own tagging action.
const TAG_ACTIONS = [
  "tag:TagResources", "tag:UntagResources",
  "acm:AddTagsToCertificate", "acm:RemoveTagsFromCertificate", "acm-pca:TagCertificateAuthority", "acm-pca:UntagCertificateAuthority",
  "autoscaling:CreateOrUpdateTags", "autoscaling:DeleteTags", "cloudtrail:AddTags", "cloudtrail:RemoveTags", "codebuild:UpdateProject",
  "dms:AddTagsToResource", "dms:RemoveTagsFromResource", "ds:AddTagsToResource", "ds:RemoveTagsFromResource",
  "ec2:CreateTags", "ec2:DeleteTags", "elasticache:AddTagsToResource", "elasticache:RemoveTagsFromResource",
  "elasticbeanstalk:AddTags", "elasticbeanstalk:RemoveTags", "elasticbeanstalk:UpdateTagsForResource",
  "elasticfilesystem:CreateTags", "elasticfilesystem:DeleteTags", "elasticloadbalancing:AddTags", "elasticloadbalancing:RemoveTags",
  "elasticmapreduce:AddTags", "elasticmapreduce:RemoveTags", "es:AddTags", "es:RemoveTags",
  "firehose:TagDeliveryStream", "firehose:UntagDeliveryStream", "glacier:AddTagsToVault", "glacier:RemoveTagsFromVault",
  "iam:Tag*", "iam:Untag*", "kinesis:AddTagsToStream", "kinesis:RemoveTagsFromStream", "logs:TagLogGroup", "logs:UntagLogGroup",
  "mq:CreateTags", "mq:DeleteTags", "rds:AddTagsToResource", "rds:RemoveTagsFromResource", "redshift:CreateTags", "redshift:DeleteTags",
  "resource-groups:Tag", "resource-groups:Untag", "route53:ChangeTagsForResource", "s3:GetBucketTagging", "s3:PutBucketTagging",
  "sagemaker:AddTags", "sagemaker:DeleteTags", "servicecatalog:UpdatePortfolio", "servicecatalog:UpdateProduct",
  "sqs:TagQueue", "sqs:UntagQueue", "ssm:AddTagsToResource", "ssm:RemoveTagsFromResource",
  "storagegateway:AddTagsToResource", "storagegateway:RemoveTagsFromResource", "workspaces:CreateTags", "workspaces:DeleteTags",
  ...["airflow", "amplify", "appconfig", "appflow", "application-autoscaling", "appmesh", "apprunner", "appstream", "appsync", "aps",
    "athena", "backup", "batch", "bedrock", "cloud9", "cloudformation", "cloudfront", "cloudwatch", "codeartifact", "codecommit",
    "codedeploy", "codepipeline", "codestar-connections", "cognito-identity", "cognito-idp", "comprehend", "config", "datasync", "dax",
    "dlm", "dynamodb", "ecr", "ecs", "eks", "elasticfilesystem", "emr-containers", "emr-serverless", "events", "fsx", "glue",
    "guardduty", "imagebuilder", "iot", "kafka", "kinesis", "kinesisanalytics", "kms", "lambda", "logs", "memorydb",
    "network-firewall", "qldb", "quicksight", "ram", "redshift-serverless", "route53resolver", "scheduler", "schemas", "secretsmanager",
    "servicecatalog", "servicediscovery", "ses", "shield", "sns", "states", "synthetics", "timestream", "transfer", "wafv2", "xray",
  ].map((s) => `${s}:*TagResource`),
];

const IAM_POLICY = JSON.stringify(
  {
    Version: "2012-10-17",
    Statement: [
      { Sid: "TagrailRead", Effect: "Allow", Action: ["tag:GetResources", "tag:GetTagKeys", "tag:GetTagValues", "config:SelectResourceConfig", "config:ListDiscoveredResources", "cloudtrail:LookupEvents"], Resource: "*" },
      { Sid: "TagrailRemediate", Effect: "Allow", Action: TAG_ACTIONS, Resource: "*" },
      { Sid: "TagrailApiGatewayTags", Effect: "Allow", Action: ["apigateway:PUT", "apigateway:POST", "apigateway:DELETE"], Resource: "arn:aws:apigateway:*::/tags/*" },
    ],
  },
  null,
  2,
);

export default function AccountsPage() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  // Deep links from the dashboard: ?account=<id> highlights a row, ?new=1 opens the creation form.
  const [params] = useSearchParams();
  const focusId = params.get("account");
  const [editing, setEditing] = useState<Account | "new" | null>(() => (params.get("new") && can("accounts:write") ? "new" : null));
  const [policyOpen, setPolicyOpen] = useState(false);
  const scanCenter = useScanCenter();
  const q = useQuery({ queryKey: ["accounts"], queryFn: api.accounts.list });
  useEffect(() => {
    if (focusId && q.data) document.getElementById(`account-${focusId}`)?.scrollIntoView({ block: "center" });
  }, [focusId, q.data]);

  const test = useMutation({
    mutationFn: api.accounts.test,
    onSuccess: (r) => { toast.push(t("accounts.testOk", { id: r.account_id, arn: r.arn }), "ok"); qc.invalidateQueries({ queryKey: ["accounts"] }); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const scan = useMutation({
    mutationFn: (id: string) => api.scans.start([id]),
    onSuccess: (s) => { qc.invalidateQueries({ queryKey: ["scans"] }); scanCenter.open(s.id); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  return (
    <div>
      <PageHeader
        icon={<Building2 />}
        title={t("accounts.title")}
        subtitle={t("accounts.subtitle")}
        actions={
          <>
            <Button size="sm" variant="secondary" icon={<ShieldCheck className="h-4 w-4" />} onClick={() => setPolicyOpen(true)}>{t("accounts.iam")}</Button>
            {can("accounts:write") && <Button size="sm" variant="primary" icon={<Plus className="h-4 w-4" />} onClick={() => setEditing("new")}>{t("accounts.new")}</Button>}
          </>
        }
      />
      <Card className="overflow-hidden">
        {q.isError ? <ErrorState error={q.error} /> : q.isPending ? <LoadingBlock rows={4} /> : q.data.accounts.length === 0 ? (
          <EmptyState icon={<Building2 />} title={t("accounts.empty")} description={t("accounts.emptyText")} action={can("accounts:write") && <Button variant="primary" onClick={() => setEditing("new")}>{t("accounts.new")}</Button>} />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-line bg-panel-2/40">
                <tr><Th>{t("accounts.name")}</Th><Th>{t("accounts.auth")}</Th><Th>{t("accounts.regions")}</Th><Th>{t("accounts.source")}</Th><Th>{t("accounts.lastScan")}</Th><Th /></tr>
              </thead>
              <tbody className="divide-y divide-line">
                {q.data.accounts.map((a) => (
                  <tr key={a.id} id={`account-${a.id}`} className={cn(!a.enabled && "opacity-60", a.id === focusId && "bg-accent/5 ring-1 ring-inset ring-accent/40")}>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2 font-medium">{a.name}{a.is_default && <Badge tone="accent">{t("accounts.default")}</Badge>}{!a.enabled && <Badge>{t("common.disabled")}</Badge>}{!a.write_enabled && <span title={t("accounts.readOnlyHint")}><Badge tone="warn">{t("accounts.readOnly")}</Badge></span>}</div>
                      <div className="font-mono text-2xs text-fg-3">{a.aws_account_id ?? "—"}{a.environment_hint ? ` · ${a.environment_hint}` : ""}</div>
                    </td>
                    <td className="px-4 py-3 text-xs">
                      <Badge>{t(`accounts.type.${a.type}`)}</Badge>
                      <div className="mt-1 max-w-[240px] truncate font-mono text-2xs text-fg-3">{a.role_arn ?? a.profile_name ?? a.access_key_id}</div>
                    </td>
                    <td className="px-4 py-3 font-mono text-2xs text-fg-2">{a.scan_regions || a.region}</td>
                    <td className="px-4 py-3 text-xs">{a.inventory_source === "config" ? "AWS Config" : "Tagging API"}</td>
                    <td className="px-4 py-3 text-xs text-fg-2">{fmtRelative(a.last_scan_at, locale)}</td>
                    <td className="px-4 py-3">
                      <div className="flex justify-end gap-1">
                        <Button size="xs" variant="ghost" icon={<PlugZap className="h-3.5 w-3.5" />} loading={test.isPending && test.variables === a.id} onClick={() => test.mutate(a.id)}>{t("accounts.test")}</Button>
                        {can("inventory:scan") && a.enabled && <Button size="xs" variant="ghost" icon={<Radar className="h-3.5 w-3.5" />} loading={scan.isPending && scan.variables === a.id} onClick={() => scan.mutate(a.id)}>{t("shell.scan")}</Button>}
                        {can("accounts:write") && <Button size="xs" variant="ghost" onClick={() => setEditing(a)}>{t("common.edit")}</Button>}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {editing && <AccountModal account={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
      <Modal open={policyOpen} onClose={() => setPolicyOpen(false)} size="lg" title={t("accounts.iam")} subtitle={t("accounts.iamHint")}>
        <div className="relative">
          <pre className="max-h-[50vh] overflow-auto rounded-xl bg-panel-2/70 p-4 font-mono text-2xs text-fg-2">{IAM_POLICY}</pre>
          <Button size="xs" variant="secondary" className="absolute right-3 top-3" icon={<Copy className="h-3.5 w-3.5" />} onClick={() => { void navigator.clipboard.writeText(IAM_POLICY); toast.push(t("common.copied"), "ok"); }}>{t("common.copy")}</Button>
        </div>
        <p className="mt-4 text-xs text-fg-3">{t("accounts.iamNote")}</p>
      </Modal>
    </div>
  );
}

function AccountModal({ account, onClose }: { account?: Account; onClose: () => void }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState<AccountInput>({
    name: account?.name ?? "", type: account?.type ?? "assume_role", region: account?.region ?? "eu-west-1",
    role_arn: account?.role_arn ?? "", external_id: account?.external_id ?? "", source_type: account?.source_type ?? "local_profile",
    profile_name: account?.profile_name ?? "", access_key_id: account?.access_key_id ?? "", secret_access_key: "",
    session_name: account?.session_name ?? "tagrail", ssl_verify: account?.ssl_verify ?? true, scan_regions: account?.scan_regions ?? "",
    inventory_source: account?.inventory_source ?? "tagging_api", environment_hint: account?.environment_hint ?? "",
    enabled: account?.enabled ?? true, is_default: account?.is_default ?? false,
  });
  const [writeEnabled, setWriteEnabled] = useState(account?.write_enabled ?? true);
  const set = <K extends keyof AccountInput>(k: K, v: AccountInput[K]) => setF((x) => ({ ...x, [k]: v }));
  const needsKeys = f.type === "access_key" || (f.type === "assume_role" && f.source_type === "access_key");
  const save = useMutation({
    mutationFn: async () => {
      const body: AccountInput = { ...f };
      if (!body.secret_access_key) delete body.secret_access_key;
      (["role_arn", "external_id", "profile_name", "access_key_id", "environment_hint"] as const).forEach((k) => { if (!body[k]) body[k] = null; });
      if (!account) return api.accounts.create({ ...body, write_enabled: writeEnabled });
      const r = await api.accounts.update(account.id, body);
      return r.account.write_enabled === writeEnabled ? r : api.accounts.setWriteAccess(r.account.id, writeEnabled);
    },
    onSuccess: () => { toast.push(t("common.saved"), "ok"); qc.invalidateQueries({ queryKey: ["accounts"] }); onClose(); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={account ? account.name : t("accounts.new")}
      footer={
        <>
          {account && can("accounts:delete") && (
            <ConfirmButton className="mr-auto" variant="danger" icon={<Trash2 className="h-4 w-4" />} title={t("accounts.delete")} message={t("accounts.deleteText", { name: account.name })}
              onConfirm={async () => { await api.accounts.remove(account.id); qc.invalidateQueries({ queryKey: ["accounts"] }); onClose(); }}>
              {t("common.delete")}
            </ConfirmButton>
          )}
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!f.name} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </>
      }
    >
      <div className="grid gap-4 md:grid-cols-2">
        <Field label={t("accounts.name")}><Input value={f.name ?? ""} onChange={(e) => set("name", e.target.value)} /></Field>
        <Field label={t("accounts.envHint")} hint={t("accounts.envHintHelp")}><Input value={f.environment_hint ?? ""} onChange={(e) => set("environment_hint", e.target.value)} placeholder="prod" /></Field>
        <Field label={t("accounts.auth")} className="md:col-span-2">
          <Segmented value={f.type ?? "assume_role"} onChange={(v) => set("type", v)} options={(["assume_role", "access_key", "local_profile"] as const).map((v) => ({ value: v, label: t(`accounts.type.${v}`) }))} />
        </Field>
        {f.type === "assume_role" && (
          <>
            <Field label="Role ARN" className="md:col-span-2"><Input className="font-mono" value={f.role_arn ?? ""} onChange={(e) => set("role_arn", e.target.value)} placeholder="arn:aws:iam::123456789012:role/TagrailRole" /></Field>
            <Field label="External ID" hint={t("accounts.externalIdHint")}><Input value={f.external_id ?? ""} onChange={(e) => set("external_id", e.target.value)} /></Field>
            <Field label={t("accounts.sourceCreds")}>
              <Select value={f.source_type} onChange={(e) => set("source_type", e.target.value as AccountInput["source_type"])}>
                <option value="local_profile">{t("accounts.sourceDefault")}</option>
                <option value="access_key">{t("accounts.type.access_key")}</option>
              </Select>
            </Field>
          </>
        )}
        {f.type === "local_profile" && <Field label={t("accounts.profile")} className="md:col-span-2"><Input className="font-mono" value={f.profile_name ?? ""} onChange={(e) => set("profile_name", e.target.value)} /></Field>}
        {needsKeys && (
          <>
            <Field label="Access key ID"><Input className="font-mono" autoComplete="off" value={f.access_key_id ?? ""} onChange={(e) => set("access_key_id", e.target.value)} /></Field>
            <Field label="Secret access key" hint={account ? t("accounts.secretKept") : undefined}><Input type="password" autoComplete="new-password" value={f.secret_access_key ?? ""} onChange={(e) => set("secret_access_key", e.target.value)} /></Field>
          </>
        )}
        <Field label={t("accounts.homeRegion")}><Input className="font-mono" value={f.region ?? ""} onChange={(e) => set("region", e.target.value)} /></Field>
        <Field label={t("accounts.regions")} hint={t("accounts.regionsHint")}><Input className="font-mono" value={f.scan_regions ?? ""} onChange={(e) => set("scan_regions", e.target.value)} placeholder="eu-west-1,eu-west-3,us-east-1" /></Field>
        <Field label={t("accounts.source")} hint={t("accounts.sourceHint")} className="md:col-span-2">
          <Segmented value={f.inventory_source ?? "tagging_api"} onChange={(v) => set("inventory_source", v)} options={[{ value: "tagging_api", label: "Resource Groups Tagging API" }, { value: "config", label: "AWS Config" }]} />
        </Field>
        <div className="space-y-3 md:col-span-2">
          <Toggle checked={!!f.enabled} onChange={(v) => set("enabled", v)} label={t("accounts.enabled")} hint={t("accounts.enabledHint")} />
          <Toggle checked={writeEnabled} onChange={setWriteEnabled} label={t("accounts.writeEnabled")} hint={t("accounts.writeEnabledHint")} />
          <Toggle checked={!!f.ssl_verify} onChange={(v) => set("ssl_verify", v)} label={t("accounts.tls")} hint={t("accounts.tlsHint")} />
          <Toggle checked={!!f.is_default} onChange={(v) => set("is_default", v)} label={t("accounts.default")} />
        </div>
      </div>
    </Modal>
  );
}
