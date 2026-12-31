import { ContentBody } from "../components/editor/ContentBody";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, Slot, SlotId, CollapsibleCard, ReadingPaneContext, useConfirm, type EditorTransform, CalloutKind } from "@radd/plugin-sdk";
import { Archive, ArchiveRestore, CopyPlus, Flag, LayoutGrid, Pencil, Star, Trash2, SlidersHorizontal } from "lucide-react";
import { Link, useNavigate } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { customFieldErrors, deniedCustomFieldKeys, errorMessage } from "../lib/api";
import { RoutePath } from "../lib/constants";
import { useArchiveItem, useCloneItem, useConvertItem, useDeleteItem, useToggleDescriptionTask, useToggleStarOnItem, useUpdateItem } from "../lib/item-mutations";
import { useItemWritability, usePermissions, usePointsEnabled, useIsAuthenticated } from "../lib/hooks";
import { useCan } from "../lib/can";
import { itemWebLinksQuery, projectTimeloggingQuery, statesQuery } from "../lib/queries";
import { itemPagesQuery } from "@radd-plugin-ui/pages/queries";
import { AttachmentParentType, ItemKind, Permission, type Item } from "../lib/types";
import { Button } from "../components/Button";
import { useIssueQuickActions } from "../components/items/quick-actions";
import { recordRecentItem, removeRecentItem } from "../lib/recent";
import { ChildCount, HiddenParentTag, KindBadge, ParentTag } from "../components/items/ItemBadges";
import { hiddenParentText } from "../components/items/ParentPicker";
import { DropdownMenu } from "../components/DropdownMenu";
import { WatchButton } from "../components/items/WatchButton";
import { AttachmentsSection } from "../components/items/AttachmentsSection";
import { LazyRichEditor as RichEditor } from "../components/editor/LazyRichEditor";
import { useImageUploader } from "../lib/useAttachmentUploader";
import { ActivityPanel } from "../components/items/ActivityPanel";
import { useRollupBatch } from "../components/items/RollupBar";
import { ChildrenSection } from "../components/items/ChildrenSection";
import { DependenciesSection, dependencyLinkCount } from "../components/items/DependenciesSection";
import { MentionsSection } from "../components/items/MentionsSection";
import { SidePanel } from "../components/SidePanel";
import { IssueProperties } from "../components/items/IssueProperties";
import { ReadingPanelView, useReadingPaneState } from "../components/reading/ReadingPane";
import { RelatedLinksSection } from "../components/items/RelatedLinksSection";
import { ItemPagesSection } from "../components/items/ItemPagesSection";
import { Callout } from "../components/Callout";
import { fieldsQuery } from "@radd-plugin-ui/fields/catalog";
import type { CustomFieldValue, CustomFields } from "@radd-plugin-ui/fields/types";
import type { Project } from "@radd-plugin-ui/projects/types";

/** Debounce for text-ish custom-field edits before PATCHing. */
const CUSTOM_FIELD_SAVE_DELAY_MS = 600;

interface ItemDetailBodyProps {
  project: Project;
  item: Item;
}

/**
 * The shared item-detail editor, rendered by the issue page (`/issues/$itemKey`) and the peek panel:
 * a reading column (summary, description, dependencies, comments) beside the `IssueProperties` rail.
 * A container query splits the two once there is room; the narrow panel stacks them, properties first.
 */
export function ItemDetailBody({ project, item }: ItemDetailBodyProps) {
  // Recently-viewed trail for the My Work dashboard (spec 37) — both the full
  // page and the peek panel render through here.
  useEffect(() => recordRecentItem(item.key, item.title), [item.key, item.title]);
  const states = useQuery(statesQuery(project.id));
  const fields = useQuery(fieldsQuery(item.project_id));
  const timelogging = useQuery(projectTimeloggingQuery(project.id));
  // Counts for the collapsed Related-links card (web links + linked docs) —
  // the same cache entries the sections read, so this costs nothing extra.
  const webLinks = useQuery(itemWebLinksQuery(item.id));
  const itemPages = useQuery(itemPagesQuery(item.id));
  const updateItem = useUpdateItem();
  const toggleDescriptionTask = useToggleDescriptionTask();
  const toggleStar = useToggleStarOnItem();
  const perms = usePermissions();
  const can = useCan();
  // Attaching is its own atom (RADD-790): a commenter who may not retitle the issue may still attach
  // to it; `item.update` implies it.
  const canAttach = perms.project(project, Permission.attachmentCreate);
  const canManageProject = perms.project(project, Permission.projectManage);
  // Per-field writability (spec 92): title/description/flag are grant-restrictable builtins, so gate
  // each on its own resolved verdict — disable up front rather than 403 on save.
  const writ = useItemWritability(project, item);
  // RADD-1153: a visitor sees no time tracking, watch, star or quick actions —
  // each would 401 or write; the rule is hide up front, never render-then-error.
  const authenticated = useIsAuthenticated();
  const timeloggingOn = Boolean(timelogging.data?.enabled) && authenticated;
  const canEditTitle = writ.fieldWritable("title");
  const canEditDescription = writ.fieldWritable("description");
  const archiveItem = useArchiveItem();
  const cloneItem = useCloneItem();
  const convertItem = useConvertItem();
  const deleteItem = useDeleteItem();
  const uploadImage = useImageUploader({ entityType: AttachmentParentType.item, entityId: item.id });
  const navigate = useNavigate();
  // Delete asks through the kit dialog (RADD-1290), from the ⋯ menu.
  const [deleteDialog, confirmDelete] = useConfirm();
  const archived = Boolean(item.archived_at);
  // Archiving is an item.update (RADD-778): `set_archived` gates on ITEM_UPDATE,
  // NOT item.delete — only the hard delete wants that, and its button already
  // sits behind project.manage, which implies it. This button was enabled for
  // everyone and answered a permission toast.
  const archiveGate = can(Permission.itemUpdate, {
    project,
    verb: archived ? "unarchive this issue" : "archive this issue",
  });
  // Clone makes a NEW issue in this project; converting rewrites THIS one, so its per-row verdict
  // (RADD-842) counts too (RADD-1592).
  const cloneGate = can(Permission.itemCreate, { project, verb: "clone issues in this project" });
  const convertGate = can(Permission.itemUpdate, {
    project,
    verb: "convert this issue",
    unless: { when: !writ.canEdit, reason: writ.reasonFor("kind") },
  });
  // Epic progress (spec 76): the rollup batch for just this item. Fetched for
  // ANY item that has children, not only epics — the subtask checklist shows
  // "2/5 done" and without the rollup it could only ever say 0 (RADD-660).
  const isEpic = item.kind === ItemKind.epic;
  const hasChildren = (item.child_count ?? 0) > 0;
  const rollupByItem = useRollupBatch([item.id], isEpic || hasChildren);
  const pointsEnabled = usePointsEnabled(project.id);

  // Local drafts (seeded per item via the `key` on ItemDetailBody).
  const [title, setTitle] = useState(item.title);
  const [description, setDescription] = useState(item.description);
  const [editingDescription, setEditingDescription] = useState(false);
  const quickActions = useIssueQuickActions(item, project.id, editingDescription);
  // A read action's transform pending for the description edit session about
  // to open — handed to the editor as its initial whole-document run.
  const [pendingTransform, setPendingTransform] = useState<EditorTransform | null>(null);
  // The reading pane (the dead-space fix, RADD-772): answers contributions open
  // land BESIDE the reading column instead of a popover or the w-72 rail.
  const pane = useReadingPaneState();
  const [customFields, setCustomFields] = useState<CustomFields>(item.custom_fields);
  const pendingCustom = useRef<CustomFields>({});
  const saveTimer = useRef<ReturnType<typeof setTimeout>>(undefined);

  useEffect(() => () => clearTimeout(saveTimer.current), []);

  const patch = (body: Parameters<typeof updateItem.mutate>[0]["patch"]) => {
    updateItem.mutate({ itemId: item.id, patch: body });
  };

  const saveTitle = () => {
    const trimmed = title.trim();
    if (trimmed && trimmed !== item.title) patch({ title: trimmed });
    else setTitle(item.title);
  };

  // RADD-1539: the version the open edit started from. Captured when the editor
  // opens, not read at save time — the item refreshes underneath an open editor
  // (realtime), and comparing against the refreshed version would wave through
  // exactly the overwrite this exists to catch.
  const descriptionBase = useRef<number | undefined>(undefined);
  const [descriptionConflict, setDescriptionConflict] = useState(false);
  const editDescription = () => {
    descriptionBase.current = item.description_version;
    setDescriptionConflict(false);
    setEditingDescription(true);
  };
  const closeDescription = () => {
    setEditingDescription(false);
    setPendingTransform(null);
    setDescriptionConflict(false);
  };

  /** `over` = the version to save over; "Keep mine" passes the CURRENT one. */
  const saveDescription = (over: number | undefined = descriptionBase.current) => {
    if (description === item.description) return closeDescription();
    updateItem.mutate(
      { itemId: item.id, patch: { description, description_version: over } },
      {
        onSuccess: closeDescription,
        // Someone else saved first. The editor stays open with this person's
        // text; the item refetches (the mutation invalidates it), so `item`
        // becomes theirs and the callout offers the two ways out.
        onError: (error) => {
          if (error instanceof ApiError && error.status === 409) setDescriptionConflict(true);
        },
      },
    );
  };

  const onCustomFieldChange = (fieldKey: string, value: CustomFieldValue) => {
    setCustomFields((previous) => ({ ...previous, [fieldKey]: value }));
    pendingCustom.current[fieldKey] = value;
    clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      const changes = pendingCustom.current;
      pendingCustom.current = {};
      // PATCH merges custom_fields server-side, so only changed keys go out.
      patch({ custom_fields: changes });
    }, CUSTOM_FIELD_SAVE_DELAY_MS);
  };

  // Registry 422s map per key. Backstop: a field-grant 403 (a grant changed after /fields/writable
  // answered) names the denied keys — both surface inline on the matching controls.
  const fieldErrors = useMemo(() => {
    if (!updateItem.isError) return {};
    const errors = customFieldErrors(updateItem.error);
    for (const key of deniedCustomFieldKeys(updateItem.error)) {
      errors[key] = "You don't have write access to this field.";
    }
    return errors;
  }, [updateItem.isError, updateItem.error]);

  return (
    <ReadingPaneContext.Provider value={pane.open}>
      <header className="flex shrink-0 flex-wrap items-center gap-2 border-b border-subtle px-4 py-3 sm:px-5">
        {item.kind === ItemKind.subtask || !authenticated ? (
          <KindBadge kind={item.kind} withLabel />
        ) : (
          <DropdownMenu
            label="Convert kind"
            widthClass="w-56"
            items={[
              {
                kind: "action",
                label: item.kind === ItemKind.epic ? "Convert to issue" : "Convert to epic",
                onSelect: () =>
                  convertItem.mutate({
                    itemId: item.id,
                    kind: item.kind === ItemKind.epic ? ItemKind.issue : ItemKind.epic,
                  }),
              },
            ]}
            trigger={({ ref, open, toggle }) => (
              <button
                type="button"
                ref={ref}
                onClick={toggle}
                aria-expanded={open}
                {...convertGate.props}
                title={convertGate.allowed ? "Convert kind — a refusal names what blocks it" : convertGate.reason}
                className="cursor-pointer rounded-md outline-focus hover:opacity-80 disabled:cursor-not-allowed disabled:hover:opacity-100"
              >
                <KindBadge kind={item.kind} withLabel />
              </button>
            )}
          />
        )}
        <span className="shrink-0 font-mono text-xs text-fg-muted">{item.key}</span>
        {item.kind === ItemKind.epic && <ChildCount count={item.child_count ?? 0} />}
        {item.parent && (
          <Link
            to={RoutePath.issue}
            params={{ itemKey: item.parent.key }}
            aria-label={`Open parent ${item.parent.key}`}
          >
            <ParentTag parent={item.parent} />
          </Link>
        )}
        {item.parent_hidden && <HiddenParentTag text={hiddenParentText(item.kind ?? ItemKind.issue)} />}
        {/* RADD-1153: every control here is a write or an account's — a visitor gets none. */}
        {authenticated && (
          <>
        <div className="ml-auto">
          <WatchButton item={item} />
        </div>
        <button
          type="button"
          onClick={() => toggleStar.mutate({ itemId: item.id, star: !item.starred })}
          aria-pressed={Boolean(item.starred)}
          title={item.starred ? "Unstar" : "Star this issue"}
          className={
            "flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs cursor-pointer " +
            (item.starred
              ? "border-amber-400/50 bg-amber-400/10 text-amber-200"
              : "border-strong text-fg-secondary hover:text-fg hover:border-emphasis")
          }
        >
          <Star size={13} fill={item.starred ? "currentColor" : "none"} aria-hidden />
          {item.starred ? "Starred" : "Star"}
        </button>
        <button
          type="button"
          // The spec-96 field gate decides; `data-needs` DECLARES the atom
          // behind it so the restricted-access proof can check the claim
          // (RADD-778). Without it a correct gate and a missing one look the
          // same to the run.
          data-needs={Permission.itemUpdate}
          data-needs-project={project.id}
          disabled={!writ.fieldWritable("flagged")}
          onClick={() => patch({ flagged: !item.flagged })}
          aria-pressed={Boolean(item.flagged)}
          title={
            writ.fieldWritable("flagged")
              ? item.flagged
                ? "Remove flag"
                : "Flag this issue"
              : writ.reasonFor("flagged")
          }
          className={
            "flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs cursor-pointer " +
            "disabled:cursor-not-allowed disabled:opacity-70 disabled:hover:border-strong " +
            (item.flagged
              ? "border-amber-500/50 bg-amber-500/10 text-amber-300"
              : "border-strong text-fg-secondary hover:text-fg hover:border-emphasis")
          }
        >
          <Flag size={13} fill={item.flagged ? "currentColor" : "none"} aria-hidden />
          {item.flagged ? "Flagged" : "Flag"}
        </button>
        {/* RADD-1290: the toggles above are one weight; everything that changes the
            issue's existence sits behind ⋯, with the destructive action last. */}
        <DropdownMenu
          label="Issue actions"
          align="end"
          items={[
            ...(isEpic
              ? [
                  {
                    kind: "action" as const,
                    label: "Open as board",
                    icon: LayoutGrid,
                    onSelect: () => void navigate({ to: RoutePath.epicBoard, params: { itemKey: item.key } }),
                  },
                  { kind: "separator" as const },
                ]
              : []),
            {
              kind: "action",
              label: archived ? "Unarchive" : "Archive",
              icon: archived ? ArchiveRestore : Archive,
              gate: archiveGate,
              onSelect: () => archiveItem.mutate({ itemId: item.id, archived: !archived }),
            },
            {
              kind: "action",
              label: cloneItem.isPending ? "Cloning…" : "Clone",
              icon: CopyPlus,
              disabled: cloneItem.isPending,
              gate: cloneGate,
              onSelect: () =>
                cloneItem.mutate(
                  { itemId: item.id },
                  { onSuccess: (created) => void navigate({ to: RoutePath.issue, params: { itemKey: created.key } }) },
                ),
            },
            ...(canManageProject
              ? [
                  { kind: "separator" as const },
                  {
                    kind: "action" as const,
                    label: "Delete…",
                    icon: Trash2,
                    danger: true,
                    onSelect: () =>
                      void confirmDelete({
                        title: `Delete ${item.key}?`,
                        message: "The issue is deleted permanently. Its audit history remains.",
                        confirmLabel: "Delete",
                        danger: true,
                      }).then((ok) => {
                        if (!ok) return;
                        deleteItem.mutate(item.id, {
                          onSuccess: () => {
                            removeRecentItem(item.key);
                            void navigate({ to: RoutePath.home, search: {} });
                          },
                        });
                      }),
                  },
                ]
              : []),
          ]}
        />
        {deleteDialog}
        {(cloneItem.isError || deleteItem.isError || archiveItem.isError) && (
          <span className="text-xs text-status-danger-ink">
            {errorMessage(cloneItem.isError ? cloneItem.error : deleteItem.isError ? deleteItem.error : archiveItem.error)}
          </span>
        )}
          </>
        )}
        {/* Plugin-contributed header actions (spec 94): a plugin adds a button next to the title
            by registering an `issue.title.action` slot — no edit here. */}
        <Slot id={SlotId.issueTitleAction} item={item} project={project} />
      </header>

      {/* Named container (`/page`): elements nested inside SMALLER containers
          (the fields card runs its own @container) can still query the page's
          width — the SidePanel collapse toggle depends on it. */}
      <div className="@container/page min-h-0 flex-1 overflow-y-auto bg-base">
        {/* min-h-full: the column fills the fold so the conversation card owns
            the page bottom instead of leaving a dead band under it. */}
        <div className="flex min-h-full flex-col p-4">
          {/* Banner + title stay ABOVE the split (the peek must show the title
              before the properties stack), so they can't live inside the
              centered reading column — instead they mirror the rail's width
              (w-72 + ml-3 + gap-3 = 19.5rem) and center to the same measure,
              keeping the title's left edge flush with the description card.
              (If the rail is collapsed the mirror is a little wide — cosmetic.) */}
          <div className="@3xl:mr-[19.5rem]">
            <div className="mx-auto w-full max-w-[64rem]">
              {archived && (
                <Callout kind={CalloutKind.warning} icon={Archive} className="mb-3">
                  This issue is archived — it's hidden from boards and lists until restored.
                </Callout>
              )}
              <input
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                onBlur={saveTitle}
                onKeyDown={(event) => {
                  if (event.key === "Enter") (event.target as HTMLInputElement).blur();
                }}
                aria-label="Title"
                maxLength={500}
                disabled={!canEditTitle}
                title={canEditTitle ? undefined : writ.reasonFor("title")}
                className="w-full rounded-md border border-transparent bg-transparent px-1.5 py-1 text-lg font-semibold text-heading hover:border-subtle focus:border-strong focus:outline-2 focus:outline-offset-1 focus:outline-focus disabled:cursor-not-allowed disabled:opacity-70 disabled:hover:border-transparent"
              />
            </div>
          </div>

          <div className="mt-3 flex flex-1 flex-col gap-3 @3xl:flex-row">
          {/* Reading column: description, dependencies, links, then the
              conversation — ALWAYS stacked (discussion belongs under the
              document), capped at a prose measure and centered in the space
              left of the edge-anchored properties rail. When the reading pane
              is open it sits BESIDE the stack (in what was dead space),
              shifting the reading measure left; below @4xl it stacks on top. */}
          <div className="order-2 flex min-w-0 flex-1 flex-col items-center gap-3 @4xl:flex-row @4xl:items-start @4xl:justify-center">
          {pane.current && (
            <ReadingPanelView
              open={pane.current}
              onClose={pane.close}
              className="order-first w-full max-w-[64rem] @4xl:sticky @4xl:top-0 @4xl:order-2 @4xl:max-h-[calc(100vh-12rem)] @4xl:w-96 @4xl:shrink-0"
            />
          )}
          <div className="flex w-full min-w-0 max-w-[64rem] flex-col gap-3">
            {/* Description + attachments are one card: they are the same act of
                reading, and splitting them would put a seam mid-thought. */}
            <section className="rounded-xl border border-subtle bg-surface p-4 shadow-lift">
            {editingDescription ? (
              <div className="flex flex-col gap-2">
                <RichEditor
                  value={description}
                  onChange={setDescription}
                  onUploadImage={uploadImage}
                  placeholder="Add a description… (toolbar above, or type markdown)"
                  autoFocus
                  quickActions={quickActions}
                  initialTransform={pendingTransform ?? undefined}
                  className="[&_.ProseMirror]:min-h-[12rem]"
                />
                {descriptionConflict && (
                  <Callout kind={CalloutKind.warning} data-description-conflict>
                    <p className="font-medium">
                      Someone else changed this description while you were editing.
                    </p>
                    <p className="mt-0.5">
                      Your text is still in the editor and has not been saved. Keep it to replace
                      their version, or take theirs and lose your edit.
                    </p>
                    <details className="mt-1.5">
                      <summary className="cursor-pointer">Show their version</summary>
                      <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-base/60 p-2 text-meta">
                        {item.description || "(empty)"}
                      </pre>
                    </details>
                    <div className="mt-2 flex gap-2">
                      <Button size="sm" onClick={() => saveDescription(item.description_version)}>
                        Keep mine
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                          setDescription(item.description);
                          closeDescription();
                        }}
                      >
                        Use theirs
                      </Button>
                    </div>
                  </Callout>
                )}
                <div className="flex gap-2">
                  <Button size="sm" onClick={() => saveDescription()} disabled={descriptionConflict}>
                    Save
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      setDescription(item.description);
                      closeDescription();
                    }}
                  >
                    Cancel
                  </Button>
                </div>
              </div>
            ) : item.description ? (
              <div className="group/desc relative rounded-md border border-transparent px-1.5 py-1 hover:border-subtle">
                <ContentBody
                  record={item}
                  context={{ entityType: "item", entityId: item.id }}
                  canEdit={canEditDescription}
                  text={item.description}
                  onToggleTask={
                    canEditDescription ? (toggle) => toggleDescriptionTask(item, toggle) : undefined
                  }
                />
                <span className="absolute right-1 top-1 hidden items-center gap-1 group-hover/desc:flex">
                  {/* Contributed read actions (RADD-1395) for every reader; a
                      transform — which opens the editor with it — only when writable. */}
                  <Slot
                    id={SlotId.contentReadAction}
                    text={item.description}
                    context={{ entityType: "item", entityId: item.id }}
                    transform={
                      canEditDescription
                        ? (transform: EditorTransform) => {
                            setPendingTransform(transform);
                            editDescription();
                          }
                        : undefined
                    }
                    subject="the description"
                  />
                  {canEditDescription && (
                    <button
                      type="button"
                      onClick={() => {
                        setPendingTransform(null);
                        editDescription();
                      }}
                      aria-label="Edit description"
                      title="Edit description"
                      className="rounded p-1 text-fg-muted hover:bg-elevated hover:text-fg cursor-pointer"
                    >
                      <Pencil size={12} aria-hidden />
                    </button>
                  )}
                </span>
              </div>
            ) : canEditDescription ? (
              <button
                type="button"
                onClick={editDescription}
                className="rounded-md border border-transparent px-1.5 py-1 text-left text-row text-fg-faint hover:border-subtle hover:text-fg-secondary cursor-pointer"
              >
                Add a description…
              </button>
            ) : (
              <p
                title={writ.reasonFor("description")}
                className="px-1.5 py-1 text-row text-fg-faint"
              >
                No description.
              </p>
            )}

            {updateItem.isError && Object.keys(fieldErrors).length === 0 && (
              <p className="mt-1 text-xs text-red-400">
                Save failed: {errorMessage(updateItem.error)}
              </p>
            )}

            <AttachmentsSection item={item} canEdit={canAttach} />
            </section>

            {/* Epic progress heads an expandable list of the children (RADD-655); subtask
                children render as a checklist (RADD-660). */}
            {item.kind !== ItemKind.subtask && (
              <ChildrenSection
                item={item}
                project={project}
                rollup={rollupByItem?.[item.id]}
                showPoints={pointsEnabled}
              />
            )}

            {/* Reference material, not first-glance info: collapsed cards with
                count chips — expanding is one click, the empty add-forms no
                longer occupy half the column (page AND peek). */}
            <CollapsibleCard title="Dependencies" count={dependencyLinkCount(item.links)}>
              <DependenciesSection project={project} item={item} />
            </CollapsibleCard>

            <MentionsSection item={item} />

            <CollapsibleCard
              title="Related links"
              count={(webLinks.data?.length ?? 0) + (itemPages.data?.length ?? 0)}
            >
              <RelatedLinksSection item={item} project={project} />
              {/* Pages pages linked to this issue (spec 43) — a block inside the
                  card, not its own section; absent when the docs module is. */}
              <ItemPagesSection item={item} />
            </CollapsibleCard>

            {/* The conversation card absorbs the leftover height (it stretches
                to the page bottom, so no dead band under it); the composer
                follows the thread and the card's tail is room for it to grow. */}
            <section className="flex flex-1 flex-col rounded-xl border border-subtle bg-surface p-4 shadow-lift">
              <ActivityPanel
                item={item}
                project={project}
                timeloggingEnabled={timeloggingOn}
              />
            </section>
          </div>
          </div>

          {/* Properties rail: every metadata field, out of the reading flow. */}
          {/* Collapsible only where it DOCKS: below @3xl the rail stacks above
              the reading column, where collapsing buys no width. */}
          <SidePanel
            panelKey="issue-rail"
            label="Fields"
            icon={SlidersHorizontal}
            sideAt="@3xl"
            frameless
            className="order-1 @3xl:order-2 @3xl:ml-3 @3xl:self-start"
            expandedClassName="flex flex-col gap-3 @3xl:w-72 @3xl:shrink-0"
          >
            <IssueProperties
              project={project}
              item={item}
              patch={patch}
              states={states.data}
              fields={fields.data ?? []}
              customFields={customFields}
              fieldErrors={fieldErrors}
              onCustomFieldChange={onCustomFieldChange}
              timeloggingEnabled={timeloggingOn}
            />
            {/* Contributed cards (the AI summary) sit under the fields on the page
                (RADD-1554): the fields are what people come to the rail to change.
                The peek keeps them on top, where there is no description beside. */}
            <Slot id={SlotId.issueRailTop} item={item} project={project} />
          </SidePanel>
          </div>
        </div>
      </div>
    </ReadingPaneContext.Provider>
  );
}
