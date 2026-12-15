import {
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  completeFromList,
  completionKeymap,
} from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import {
  bracketMatching,
  foldGutter,
  foldKeymap,
  indentOnInput,
  indentUnit,
  LanguageDescription,
  syntaxHighlighting,
} from "@codemirror/language";
import { languages } from "@codemirror/language-data";
import { lintGutter, lintKeymap } from "@codemirror/lint";
import { unifiedMergeView } from "@codemirror/merge";
import { highlightSelectionMatches, search, searchKeymap } from "@codemirror/search";
import { Compartment, EditorState, Prec, type Extension } from "@codemirror/state";
import {
  crosshairCursor,
  drawSelection,
  dropCursor,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  highlightSpecialChars,
  keymap,
  lineNumbers,
  rectangularSelection,
  tooltips,
} from "@codemirror/view";
import { classHighlighter } from "@lezer/highlight";
import { useEffect, useMemo, useRef, useState } from "react";
import { countLines, CountsView, tagOf } from "./counts";
import { get, post } from "./api";
import { rename, show, usesOf, type Session, type Use } from "./session";
import type { FileChange } from "./types";

const nonce = document.querySelector<HTMLMetaElement>('meta[name="csp-nonce"]')?.content ?? "";

const look: Extension = [
  EditorView.cspNonce.of(nonce),
  lineNumbers(),
  highlightSpecialChars(), // such as reversed writing, which can hide what code does
  syntaxHighlighting(classHighlighter),
];

const editing: Extension = [
  history(),
  foldGutter(),
  drawSelection(),
  dropCursor(),
  EditorState.allowMultipleSelections.of(true),
  indentOnInput(),
  bracketMatching(),
  closeBrackets(),
  rectangularSelection(),
  crosshairCursor(),
  highlightActiveLine(),
  highlightActiveLineGutter(),
  highlightSelectionMatches(),
  search({ top: true }),
  autocompletion({ activateOnTypingDelay: 60 }),
  lintGutter(),
  // Tab indents; Escape then Tab leaves the editor, for people who use the keyboard.
  keymap.of([
    ...closeBracketsKeymap,
    ...completionKeymap,
    ...searchKeymap,
    ...foldKeymap,
    ...lintKeymap,
    ...historyKeymap,
    ...defaultKeymap,
    indentWithTab,
  ]),
];

/** How this file indents, so that new lines look like the old ones. */
function indentOf(text: string, path: string): string {
  if (/^\t/m.test(text)) return "\t";
  const steps = [...text.matchAll(/^( +)\S/gm)].map((found) => found[1]?.length ?? 0);
  const width = steps.length
    ? Math.min(...steps.filter((step) => step > 1), 8)
    : /\.pyi?$/.test(path)
      ? 4
      : 2;
  return " ".repeat(width === 8 || width < 2 ? 4 : width);
}

function withLanguage(view: EditorView, path: string, place: Compartment) {
  const known = LanguageDescription.matchFilename(languages, path.split("/").pop() ?? "");
  void known?.load().then((support) => view.dispatch({ effects: place.reconfigure(support) }));
}

/** Read-only text, such as a file somewhere else in the repo. */
export function ReadOnly(props: {
  path: string;
  text: string;
  onView?: (view: EditorView) => void;
}) {
  const holder = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!holder.current) return;
    const language = new Compartment();
    const view = new EditorView({
      parent: holder.current,
      state: EditorState.create({
        doc: props.text,
        extensions: [
          look,
          foldGutter(),
          search({ top: true }),
          keymap.of([...searchKeymap, ...foldKeymap]),
          highlightActiveLine(),
          language.of([]),
          EditorState.readOnly.of(true),
        ],
      }),
    });
    withLanguage(view, props.path, language);
    props.onView?.(view);
    return () => view.destroy();
  }, [props.path, props.text]);
  return <div ref={holder} className="code" />;
}

export type EditorProps = {
  task: string;
  /** `old` is what it is compared with, `new` what it starts from. */
  file: FileChange;
  /** Given when the new side can be edited. */
  onChange?: (text: string) => void;
  session?: Session | null;
  /** The language server is up, or it is sure that there is none. */
  ready?: "" | "ready" | "none";
  onOther?: (files: { path: string; seen: string; new: string }[]) => void;
};

/** One file as a diff. Green and plain lines can be edited; removed lines are fixed. */
export function CodeDiff(props: EditorProps) {
  const { file, session, ready } = props;
  const holder = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const help = useRef(new Compartment());
  const change = useRef(props.onChange);
  change.current = props.onChange;
  const live = useRef(props);
  live.current = props;
  const editable = props.onChange !== undefined && file.new !== null;
  const [asking, setAsking] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  const [uses, setUses] = useState<Use[] | null>(null);

  useEffect(() => {
    if (!holder.current || file.source) return;
    const language = new Compartment();
    const format = (editor: EditorView) => {
      const text = editor.state.doc.toString();
      setSaid("");
      post<{ text: string }>(`tasks/${live.current.task}/format`, { path: file.path, text }).then(
        ({ text: better }) => {
          if (better !== text && editor.state.doc.toString() === text)
            editor.dispatch({ changes: smallest(text, better), userEvent: "format" });
        },
        (problem: unknown) => {
          if (!live.current.session?.format(editor)) setSaid(String((problem as Error).message));
        },
      );
      return true;
    };
    const editor = new EditorView({
      parent: holder.current,
      state: EditorState.create({
        doc: file.new ?? "",
        extensions: [
          look,
          language.of([]),
          help.current.of([]),
          // Outside the frame of the file, which would cut them off.
          tooltips({ parent: holder.current.closest("dialog") ?? document.body }),
          indentUnit.of(indentOf(file.new ?? "", file.path)),
          editable
            ? [
                Prec.high(
                  keymap.of([
                    { key: "Shift-Alt-f", run: format, preventDefault: true },
                    {
                      key: "Shift-F12",
                      preventDefault: true,
                      run: (at) => {
                        const session = live.current.session;
                        if (!session?.client) return false;
                        usesOf(at, session).then(setUses, (problem: unknown) =>
                          setSaid(String((problem as Error).message)),
                        );
                        return true;
                      },
                    },
                    {
                      key: "F2",
                      preventDefault: true,
                      run: (at) => {
                        const word = at.state.wordAt(at.state.selection.main.head);
                        if (!live.current.session?.client || !word) return false;
                        setAsking(at.state.sliceDoc(word.from, word.to));
                        return true;
                      },
                    },
                  ]),
                ),
                editing,
              ]
            : keymap.of(defaultKeymap),
          unifiedMergeView({
            original: file.old ?? "",
            mergeControls: false,
            highlightChanges: true,
            gutter: false,
            ...(editable ? {} : { collapseUnchanged: { margin: 3, minSize: 6 } }),
          }),
          EditorState.readOnly.of(!editable),
          EditorView.editable.of(editable),
          EditorView.contentAttributes.of({ "aria-label": `Code of ${file.path}` }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) change.current?.(update.state.doc.toString());
          }),
        ],
      }),
    });
    view.current = editor;
    withLanguage(editor, file.path, language);
    if (editable) {
      const first = editor.dom.querySelector(".cm-changedLine, .cm-insertedLine");
      if (first) {
        const at = editor.posAtDOM(first);
        editor.dispatch({ effects: EditorView.scrollIntoView(at, { y: "center" }) });
      }
    }
    return () => {
      view.current = null;
      editor.destroy();
    };
  }, [file, editable]);

  useEffect(() => {
    const editor = view.current;
    if (!editor || !editable) return;
    const place = help.current;
    if (ready === "ready" && session)
      editor.dispatch({ effects: place.reconfigure(session.extension(file.path)) });
    if (ready === "none") {
      let over = false;
      void get<{ words: string[] }>(
        `tasks/${props.task}/words?path=${encodeURIComponent(file.path)}`,
      ).then(({ words }) => {
        if (over) return;
        const source = completeFromList(words.map((label) => ({ label, type: "text" })));
        const offer = EditorState.languageData.of(() => [{ autocomplete: source }]);
        editor.dispatch({ effects: place.reconfigure(offer) });
      });
      return () => {
        over = true;
      };
    }
  }, [ready, session, file, editable, props.task]);

  const counts = useMemo(() => countLines(file.old, file.new), [file.old, file.new]);
  if (file.source)
    return (
      <section className="diff">
        <div className="fh">
          <span className="fname clip">{file.path}</span>
          <span className="tag">Not text, {Math.ceil(file.size / 1024)} KB</span>
        </div>
      </section>
    );
  return (
    <section className="diff">
      <div className="fh">
        <span className="fname clip" title={file.path}>
          {file.path}
        </span>
        <span className="tag">{tagOf(file)}</span>
        <CountsView counts={counts} />
      </div>
      {asking !== null && (
        <form
          className="rename"
          onSubmit={(event) => {
            event.preventDefault();
            const editor = view.current;
            if (!editor || !session) return;
            setAsking(null);
            rename(editor, session, asking).then(
              (others) => {
                if (others.length) props.onOther?.(others);
                editor.focus();
              },
              (problem: unknown) => setSaid(String((problem as Error).message)),
            );
          }}
        >
          <input
            aria-label="New name"
            value={asking}
            autoFocus
            spellCheck={false}
            onChange={(event) => setAsking(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") setAsking(null);
            }}
          />
          <button className="go">Rename</button>
        </form>
      )}
      {uses && session && (
        <div className="uses" role="region" aria-label="Uses">
          <div className="fh">
            <span>{uses.length} uses</span>
            <button className="quiet" onClick={() => setUses(null)}>
              Close
            </button>
          </div>
          <ul>
            {uses.map((use, index) => (
              <li key={index}>
                <button className="link" onClick={() => void show(session, use.uri, use.line)}>
                  <code>
                    {use.name}:{use.line}
                  </code>
                </button>{" "}
                <code className="dim">{use.text}</code>
              </li>
            ))}
          </ul>
        </div>
      )}
      {said && (
        <p className="error" role="alert">
          {said}
        </p>
      )}
      <div
        ref={holder}
        className={`code ${file.old === null ? "added" : ""} ${file.new === null ? "gone" : ""} ${editable ? "editing" : ""}`}
      />
    </section>
  );
}

/** Only the part between the first and the last difference, so that the cursor stays put. */
function smallest(from: string, to: string) {
  let start = 0;
  while (start < from.length && from[start] === to[start]) start++;
  let end = 0;
  while (
    end < Math.min(from.length, to.length) - start &&
    from[from.length - 1 - end] === to[to.length - 1 - end]
  )
    end++;
  return { from: start, to: from.length - end, insert: to.slice(start, to.length - end) };
}
