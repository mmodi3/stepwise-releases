import {
  formatDocument,
  hoverTooltips,
  jumpToDefinitionKeymap,
  LSPClient,
  LSPPlugin,
  serverCompletion,
  serverDiagnostics,
  signatureHelp,
  Workspace,
  type Transport,
  type WorkspaceFile,
} from "@codemirror/lsp-client";
import { Text, type ChangeSet, type Extension } from "@codemirror/state";
import { closeHoverTooltips, EditorView, keymap } from "@codemirror/view";
import { get, token } from "./api";

/** A note about a name closes when the pointer leaves the code or Escape is pressed. In Safari's
 * engine it could stay open over the code and take the next click. */
const closeHoverOnLeave = EditorView.domEventHandlers({
  mouseleave: (_event, view) => void view.dispatch({ effects: closeHoverTooltips }),
  keydown: (event, view) => {
    if (event.key === "Escape") view.dispatch({ effects: closeHoverTooltips });
    return false;
  },
});

const LANGUAGES: Record<string, string> = {
  py: "python",
  pyi: "python",
  ts: "typescript",
  mts: "typescript",
  cts: "typescript",
  tsx: "typescriptreact",
  js: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  jsx: "javascriptreact",
  rs: "rust",
  go: "go",
  c: "c",
  h: "cpp",
  cc: "cpp",
  cpp: "cpp",
  hpp: "cpp",
};

const languageOf = (path: string) => LANGUAGES[path.split(".").pop()?.toLowerCase() ?? ""] ?? "";

/** Files that one server can handle together share one connection. */
export function familyOf(path: string): string {
  const language = languageOf(path);
  if (language.startsWith("typescript") || language.startsWith("javascript")) return "web";
  return language === "cpp" ? "c" : language;
}

const KEPT = new Set("P CODE PRE EM STRONG UL OL LI BR HR H1 H2 H3 H4 H5 H6 SPAN DIV".split(" "));

/** Text from the repo is shown as plain formatted text: no links, pictures or styles. */
export function plainHTML(html: string): string {
  const parsed = new DOMParser().parseFromString(html, "text/html");
  for (const element of [...parsed.body.querySelectorAll("*")]) {
    if (!KEPT.has(element.tagName)) {
      element.replaceWith(parsed.createTextNode(element.textContent ?? ""));
      continue;
    }
    for (const { name } of [...element.attributes])
      if (name !== "class") element.removeAttribute(name);
  }
  return parsed.body.innerHTML;
}

type Opened = WorkspaceFile & { views: EditorView[] };

class RepoWorkspace extends Workspace {
  files: Opened[] = [];
  private versions: Record<string, number> = {};

  constructor(
    client: LSPClient,
    private session: Session,
  ) {
    super(client);
  }

  private next(uri: string) {
    return (this.versions[uri] = (this.versions[uri] ?? -1) + 1);
  }

  syncFiles() {
    const updates: { file: WorkspaceFile; prevDoc: Text; changes: ChangeSet }[] = [];
    for (const file of this.files) {
      const view = file.getView();
      const plugin = view && LSPPlugin.get(view);
      if (!view || !plugin || plugin.unsyncedChanges.empty) continue;
      updates.push({ changes: plugin.unsyncedChanges, file, prevDoc: file.doc });
      file.doc = view.state.doc;
      file.version = this.next(file.uri);
      plugin.clear();
    }
    return updates;
  }

  openFile(uri: string, languageId: string, view: EditorView) {
    const views = [view];
    const file: Opened = {
      uri,
      languageId,
      version: this.next(uri),
      doc: view.state.doc,
      views,
      getView: () => views[0] ?? null,
    };
    this.files = [...this.files.filter((other) => other.uri !== uri), file];
    this.client.didOpen(file);
  }

  closeFile(uri: string, view: EditorView) {
    const file = this.files.find((other) => other.uri === uri && other.views.includes(view));
    if (!file) return;
    this.files = this.files.filter((other) => other !== file);
    this.client.didClose(uri);
  }

  override async requestFile(uri: string): Promise<WorkspaceFile | null> {
    const open = this.getFile(uri);
    if (open) return open;
    const text = await this.session.textOf(uri).catch(() => null);
    if (text === null) return null;
    const languageId = languageOf(uri);
    return { uri, languageId, version: 0, doc: Text.of(text.split("\n")), getView: () => null };
  }

  override async displayFile(uri: string): Promise<EditorView | null> {
    const open = this.getFile(uri)?.getView();
    if (open) return open;
    const text = await this.session.textOf(uri).catch(() => null);
    return text === null ? null : this.session.peek(this.session.nameOf(uri), text);
  }
}

export type Peek = (title: string, text: string) => Promise<EditorView | null>;

/** One language server, for as long as an editor needs it. */
export class Session {
  client: LSPClient | null = null;
  private socket: WebSocket;
  private root = "";
  private hearers = new Set<(message: string) => void>();

  constructor(
    readonly task: string,
    path: string,
    readonly peek: Peek,
    private changed: (status: "ready" | "none", why: string) => void,
  ) {
    this.socket = new WebSocket(`ws://${location.host}/api/edit`);
    this.socket.onopen = () => this.socket.send(JSON.stringify({ token, task, path }));
    this.socket.onmessage = (event) => this.heard(String(event.data));
    this.socket.onclose = () => this.ended("The language server ended.");
  }

  private heard(message: string) {
    if (this.client) {
      for (const hearer of this.hearers) hearer(message);
      return;
    }
    const first = JSON.parse(message) as { root?: string; none?: string };
    if (!first.root) return this.ended(first.none ?? "");
    this.root = first.root;
    const transport: Transport = {
      send: (text) => {
        if (this.socket.readyState === WebSocket.OPEN) this.socket.send(text);
      },
      subscribe: (hearer) => void this.hearers.add(hearer),
      unsubscribe: (hearer) => void this.hearers.delete(hearer),
    };
    const client = new LSPClient({
      rootUri: this.root,
      timeout: 15_000,
      sanitizeHTML: plainHTML,
      workspace: (owner) => new RepoWorkspace(owner, this),
      extensions: [
        serverCompletion(),
        hoverTooltips(),
        closeHoverOnLeave,
        signatureHelp(),
        serverDiagnostics(),
        keymap.of([...jumpToDefinitionKeymap]),
      ],
    });
    this.client = client.connect(transport);
    this.client.initializing.then(
      () => this.changed("ready", ""),
      () => this.ended("The language server did not start."),
    );
  }

  private ended(why: string) {
    if (this.hearers.size || !this.client) this.changed("none", why);
    this.hearers.clear();
  }

  uriOf(path: string): string {
    const parts = path.split("/").map((part) =>
      encodeURIComponent(part)
        .replace(/%(3A|40|24|26|2B|2C|3B|3D)/g, decodeURIComponent)
        .replace(/[[\]]/g, encodeURIComponent),
    );
    return `${this.root}/${parts.join("/")}`;
  }

  /** The path in the repo, or null for a file outside it. */
  pathOf(uri: string): string | null {
    return uri.startsWith(`${this.root}/`)
      ? decodeURIComponent(uri.slice(this.root.length + 1))
      : null;
  }

  nameOf(uri: string): string {
    return this.pathOf(uri) ?? decodeURIComponent(uri.split("/").slice(-2).join("/"));
  }

  async textOf(uri: string): Promise<string> {
    const path = this.pathOf(uri);
    const { text } =
      path !== null
        ? await get<{ text: string | null }>(
            `tasks/${this.task}/file?path=${encodeURIComponent(path)}`,
          )
        : await get<{ text: string }>(`tasks/${this.task}/library?uri=${encodeURIComponent(uri)}`);
    if (text === null) throw new Error("That file is not there.");
    return text;
  }

  extension(path: string): Extension {
    return this.client?.plugin(this.uriOf(path), languageOf(path)) ?? [];
  }

  format(view: EditorView): boolean {
    return !!this.client?.serverCapabilities?.documentFormattingProvider && formatDocument(view);
  }

  close() {
    this.hearers.clear();
    this.client = null;
    this.socket.onclose = null;
    this.socket.close();
  }
}

type Range = { start: { line: number; character: number }; end: { line: number; character: number } };
type TextEdit = { range: Range; newText: string };
type WorkspaceEdit = {
  changes?: Record<string, TextEdit[]>;
  documentChanges?: { textDocument?: { uri: string }; edits?: TextEdit[] }[];
};

/** The same name elsewhere in the same file. */
async function marks(client: LSPClient, plugin: LSPPlugin, view: EditorView): Promise<Range[]> {
  const found = await client.request<object, { range: Range }[] | null>(
    "textDocument/documentHighlight",
    {
      textDocument: { uri: plugin.uri },
      position: plugin.toPosition(view.state.selection.main.head),
    },
  );
  return (found ?? []).map(({ range }) => range);
}

export type Use = { uri: string; name: string; line: number; text: string };

/** Where the name at the cursor is used, also in files that are not open. */
export async function usesOf(view: EditorView, session: Session): Promise<Use[]> {
  const plugin = LSPPlugin.get(view);
  const client = session.client;
  if (!plugin || !client) return [];
  client.sync();
  const found = await client.request<object, { uri: string; range: Range }[] | null>(
    "textDocument/references",
    {
      textDocument: { uri: plugin.uri },
      position: plugin.toPosition(view.state.selection.main.head),
      context: { includeDeclaration: true },
    },
  );
  const all = [...(found ?? [])];
  if (!all.some(({ uri }) => uri === plugin.uri))
    for (const range of await marks(client, plugin, view)) all.push({ uri: plugin.uri, range });
  const texts = new Map<string, string[]>();
  const uses: Use[] = [];
  for (const { uri, range } of all) {
    if (!texts.has(uri)) {
      const open = client.workspace.getFile(uri)?.getView();
      const text = open ? open.state.doc.toString() : await session.textOf(uri).catch(() => "");
      texts.set(uri, text.split("\n"));
    }
    const line = range.start.line;
    const text = texts.get(uri)?.[line]?.trim() ?? "";
    uses.push({ uri, name: session.nameOf(uri), line: line + 1, text });
  }
  return uses;
}

/** Brings a line of any file in front of the person. */
export async function show(session: Session, uri: string, line: number): Promise<void> {
  const view = await session.client?.workspace.displayFile(uri);
  if (!view) return;
  const at = view.state.doc.line(Math.min(line, view.state.doc.lines)).from;
  view.dispatch({ selection: { anchor: at }, scrollIntoView: true });
  view.focus();
}

/** Gives the name at the cursor another name, also in files that are not open. */
export async function rename(
  view: EditorView,
  session: Session,
  newName: string,
): Promise<{ path: string; seen: string; new: string }[]> {
  const plugin = LSPPlugin.get(view);
  const client = session.client;
  if (!plugin || !client) return [];
  client.sync();
  const answer = await client.request<object, WorkspaceEdit | null>("textDocument/rename", {
    textDocument: { uri: plugin.uri },
    position: plugin.toPosition(view.state.selection.main.head),
    newName,
  });
  const byFile = new Map<string, TextEdit[]>(Object.entries(answer?.changes ?? {}));
  for (const change of answer?.documentChanges ?? [])
    if (change.textDocument && change.edits) byFile.set(change.textDocument.uri, change.edits);
  if (byFile.size && !byFile.has(plugin.uri)) {
    // A file that is not on disk yet is left out by some servers, though they know its names.
    const here = await marks(client, plugin, view);
    byFile.set(plugin.uri, here.map((range) => ({ range, newText: newName })));
  }
  const others: { path: string; seen: string; new: string }[] = [];
  for (const [uri, edits] of byFile) {
    const open = client.workspace.getFile(uri)?.getView();
    const path = session.pathOf(uri);
    if (path === null) continue;
    const seen = open ? open.state.doc.toString() : await session.textOf(uri);
    const doc = Text.of(seen.split("\n"));
    const at = (position: Range["start"]) =>
      Math.min(doc.line(position.line + 1).from + position.character, doc.length);
    const changes = edits.map(({ range, newText }) => ({
      from: at(range.start),
      to: at(range.end),
      insert: newText,
    }));
    if (open) {
      open.dispatch({ changes, userEvent: "rename" });
      continue;
    }
    let text = seen;
    for (const change of [...changes].sort((a, b) => b.from - a.from))
      text = text.slice(0, change.from) + change.insert + text.slice(change.to);
    others.push({ path, seen, new: text });
  }
  return others;
}
