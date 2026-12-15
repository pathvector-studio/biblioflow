"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ClipboardCopy } from "lucide-react";
import { toast } from "sonner";
import { api, describeError } from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { useI18n } from "@/lib/i18n";
import { useWorkspace } from "@/lib/session";
import {
  WEBHOOK_EVENT_TYPES,
  type Webhook,
  type WebhookDelivery,
  type WebhookWithSecret,
  type Workspace,
} from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";

export function WebhooksPanel() {
  const { t } = useI18n();
  const { workspaces } = useWorkspace();
  const owned = workspaces.filter((w) => w.role === "owner");
  return (
    <section className="space-y-4">
      <h2 className="text-base font-semibold">{t.settings.webhooksTitle}</h2>
      <p className="text-sm text-muted-foreground">{t.settings.webhooksHelp}</p>
      {owned.length === 0 && <p className="text-sm text-muted-foreground">{t.settings.webhooksNoOwner}</p>}
      {owned.map((w) => (
        <WorkspaceWebhooks key={w.id} workspace={w} />
      ))}
    </section>
  );
}

function WorkspaceWebhooks({ workspace }: { workspace: Workspace }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const base = `/workspaces/${workspace.id}/webhooks`;
  const key = ["webhooks", workspace.id];
  const list = useQuery({ queryKey: key, queryFn: () => api.get<Webhook[]>(base) });

  const [url, setUrl] = useState("");
  const [description, setDescription] = useState("");
  const [events, setEvents] = useState<string[]>([...WEBHOOK_EVENT_TYPES]);
  // 秘密は state にだけ置く（react-query のキャッシュや storage には入れない）
  const [secret, setSecret] = useState<{ url: string; value: string } | null>(null);
  const [deleting, setDeleting] = useState<Webhook | null>(null);
  const [rotating, setRotating] = useState<Webhook | null>(null);
  const [openDeliveries, setOpenDeliveries] = useState<string | null>(null);

  const refresh = () => queryClient.invalidateQueries({ queryKey: key });
  const onError = (e: unknown) => toast.error(describeError(t, e));

  const add = useMutation({
    mutationFn: () =>
      api.post<WebhookWithSecret>(base, { url: url.trim(), description: description.trim(), events }),
    onSuccess: (w) => {
      setSecret({ url: w.url_display, value: w.secret });
      setUrl("");
      setDescription("");
      void refresh();
    },
    onError: (e) => toast.error(describeError(t, e, { 409: t.settings.webhooksLimit })),
  });

  const toggle = useMutation({
    mutationFn: (w: Webhook) => api.patch<Webhook>(`${base}/${w.id}`, { enabled: !w.enabled }),
    onSuccess: () => refresh(),
    onError,
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.del(`${base}/${id}`),
    onSuccess: () => refresh(),
    onError,
  });

  const rotate = useMutation({
    mutationFn: (w: Webhook) => api.post<WebhookWithSecret>(`${base}/${w.id}/rotate-secret`),
    onSuccess: (w) => setSecret({ url: w.url_display, value: w.secret }),
    onError,
  });

  const test = useMutation({
    mutationFn: (w: Webhook) => api.post<{ event_id: string }>(`${base}/${w.id}/test`),
    onSuccess: (_r, w) => {
      toast.success(t.settings.webhooksTestQueued);
      setOpenDeliveries(w.id);
      for (const ms of [3000, 8000]) {
        setTimeout(() => {
          void refresh();
          void queryClient.invalidateQueries({ queryKey: ["webhook-deliveries", workspace.id, w.id] });
        }, ms);
      }
    },
    onError,
  });

  return (
    <div className="space-y-3 rounded-md border p-3">
      <h3 className="font-medium">{workspace.name}</h3>

      {secret && (
        <div className="space-y-2 rounded-md border border-primary p-3 text-sm">
          <p className="font-medium">{t.settings.webhooksSecretTitle}</p>
          <p className="break-all text-xs text-muted-foreground">{secret.url}</p>
          <p>{t.settings.webhooksSecretShownOnce}</p>
          <div className="flex items-center gap-2">
            <code className="min-w-0 flex-1 break-all rounded bg-muted px-2 py-1 text-xs">{secret.value}</code>
            <Button
              size="sm"
              variant="outline"
              onClick={async () => {
                if (await copyText(secret.value)) toast.success(t.common.copied);
                else toast.error(t.common.copyFailed);
              }}
            >
              <ClipboardCopy className="h-3.5 w-3.5" />
              {t.common.copy}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setSecret(null)}>
              {t.common.close}
            </Button>
          </div>
        </div>
      )}

      {list.isError && <p className="text-sm text-destructive">{describeError(t, list.error)}</p>}
      {list.data?.length === 0 && <p className="text-sm text-muted-foreground">{t.settings.webhooksNone}</p>}
      {(list.data ?? []).map((w) => (
        <WebhookRow
          key={w.id}
          workspaceId={workspace.id}
          webhook={w}
          showDeliveries={openDeliveries === w.id}
          onToggleDeliveries={() => setOpenDeliveries(openDeliveries === w.id ? null : w.id)}
          onToggleEnabled={() => toggle.mutate(w)}
          onTest={() => test.mutate(w)}
          onRotate={() => setRotating(w)}
          onDelete={() => setDeleting(w)}
        />
      ))}

      <form
        className="space-y-3 border-t pt-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (url.trim() && events.length > 0) add.mutate();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor={`wh-url-${workspace.id}`}>{t.settings.webhooksUrl}</Label>
            <Input
              id={`wh-url-${workspace.id}`}
              type="url"
              required
              maxLength={2000}
              placeholder={t.settings.webhooksUrlPlaceholder}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`wh-desc-${workspace.id}`}>{t.settings.webhooksDescription}</Label>
            <Input
              id={`wh-desc-${workspace.id}`}
              maxLength={200}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>
        </div>
        <fieldset className="space-y-1 text-sm">
          <legend className="mb-1 text-xs font-medium text-muted-foreground">{t.settings.webhooksEvents}</legend>
          {WEBHOOK_EVENT_TYPES.map((ev) => (
            <label key={ev} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={events.includes(ev)}
                onChange={(e) => setEvents((prev) => (e.target.checked ? [...prev, ev] : prev.filter((x) => x !== ev)))}
              />
              <code className="text-xs">{ev}</code>
              <span className="text-xs text-muted-foreground">{t.settings.webhooksEventDesc[ev]}</span>
            </label>
          ))}
        </fieldset>
        <Button type="submit" disabled={add.isPending || !url.trim() || events.length === 0}>
          {t.settings.webhooksAdd}
        </Button>
        <p className="text-xs text-muted-foreground">{t.settings.webhooksLimit}</p>
      </form>

      <AlertDialog open={rotating !== null} onOpenChange={(o) => !o && setRotating(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{t.settings.webhooksRotateTitle}</AlertDialogTitle>
          <AlertDialogDescription>
            {rotating?.url_display}
            <br />
            {t.settings.webhooksRotateBody}
          </AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel>{t.common.cancel}</AlertDialogCancel>
            <AlertDialogAction onClick={() => rotating && rotate.mutate(rotating)}>
              {t.settings.webhooksRotate}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={deleting !== null} onOpenChange={(o) => !o && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{t.settings.webhooksDeleteTitle}</AlertDialogTitle>
          <AlertDialogDescription>
            {deleting?.url_display}
            <br />
            {t.settings.webhooksDeleteBody}
          </AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel>{t.common.cancel}</AlertDialogCancel>
            <AlertDialogAction onClick={() => deleting && remove.mutate(deleting.id)}>
              {t.settings.webhooksDelete}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function WebhookRow({
  workspaceId,
  webhook: w,
  showDeliveries,
  onToggleDeliveries,
  onToggleEnabled,
  onTest,
  onRotate,
  onDelete,
}: {
  workspaceId: string;
  webhook: Webhook;
  showDeliveries: boolean;
  onToggleDeliveries: () => void;
  onToggleEnabled: () => void;
  onTest: () => void;
  onRotate: () => void;
  onDelete: () => void;
}) {
  const { t, locale } = useI18n();
  return (
    <div className="space-y-1.5 border-t pt-2 text-sm first:border-t-0 first:pt-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 space-y-0.5">
          <code className="break-all text-xs">{w.url_display}</code>
          {w.description && <p className="text-xs text-muted-foreground">{w.description}</p>}
        </div>
        <Badge variant={w.enabled ? "primary" : "outline"}>
          {w.enabled ? t.settings.webhooksEnabled : t.settings.webhooksDisabled}
        </Badge>
      </div>
      <div className="flex flex-wrap gap-1">
        {w.events.map((ev) => (
          <Badge key={ev}>{ev}</Badge>
        ))}
      </div>
      {w.disabled_reason === "failures" && (
        <p className="rounded border border-destructive px-2 py-1 text-xs text-destructive">
          {t.settings.webhooksDisabledFailures}
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        {t.settings.webhooksLastDelivery}:{" "}
        {w.last_delivery_at ? (
          <>
            {new Date(w.last_delivery_at).toLocaleString(locale)}{" "}
            <span className={w.last_delivery_ok ? "" : "text-destructive"}>
              ({w.last_delivery_ok ? t.settings.webhooksOk : t.settings.webhooksFailed})
            </span>
          </>
        ) : (
          t.settings.webhooksNeverDelivered
        )}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" onClick={onToggleEnabled}>
          {w.enabled ? t.settings.webhooksDisable : t.settings.webhooksEnable}
        </Button>
        <Button size="sm" variant="outline" onClick={onTest}>
          {t.settings.webhooksTest}
        </Button>
        <Button size="sm" variant="outline" onClick={onRotate}>
          {t.settings.webhooksRotate}
        </Button>
        <Button size="sm" variant="outline" onClick={onDelete}>
          {t.settings.webhooksDelete}
        </Button>
        <Button size="sm" variant="ghost" onClick={onToggleDeliveries}>
          {showDeliveries ? t.settings.webhooksHideDeliveries : t.settings.webhooksShowDeliveries}
        </Button>
      </div>
      {showDeliveries && <Deliveries workspaceId={workspaceId} webhookId={w.id} />}
    </div>
  );
}

function Deliveries({ workspaceId, webhookId }: { workspaceId: string; webhookId: string }) {
  const { t, locale } = useI18n();
  const q = useQuery({
    queryKey: ["webhook-deliveries", workspaceId, webhookId],
    queryFn: () => api.get<WebhookDelivery[]>(`/workspaces/${workspaceId}/webhooks/${webhookId}/deliveries`),
  });
  if (q.isError) return <p className="text-sm text-destructive">{describeError(t, q.error)}</p>;
  if (q.data?.length === 0) return <p className="text-xs text-muted-foreground">{t.settings.webhooksNoDeliveries}</p>;
  return (
    <div className="overflow-x-auto rounded-md border">
      <table className="w-full text-xs">
        <thead className="bg-muted text-left text-muted-foreground">
          <tr>
            <th className="px-2 py-1.5">{t.settings.webhooksColTime}</th>
            <th className="px-2 py-1.5">{t.settings.webhooksColEvent}</th>
            <th className="px-2 py-1.5">{t.settings.webhooksColAttempt}</th>
            <th className="px-2 py-1.5">{t.settings.webhooksColHost}</th>
            <th className="px-2 py-1.5">{t.settings.webhooksColResult}</th>
            <th className="px-2 py-1.5">{t.settings.webhooksColDuration}</th>
          </tr>
        </thead>
        <tbody>
          {(q.data ?? []).map((d) => (
            <tr key={d.id} className="border-t">
              <td className="px-2 py-1.5">{new Date(d.created_at).toLocaleString(locale)}</td>
              <td className="px-2 py-1.5 font-mono">{d.event_type}</td>
              <td className="px-2 py-1.5">{d.attempt}</td>
              <td className="px-2 py-1.5 font-mono">{d.host}</td>
              <td className={d.outcome === "success" ? "px-2 py-1.5" : "px-2 py-1.5 text-destructive"}>
                {d.status_code !== null ? `${d.status_code} ` : ""}
                {t.settings.webhooksOutcome[d.outcome]}
              </td>
              <td className="px-2 py-1.5">{d.duration_ms} ms</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
