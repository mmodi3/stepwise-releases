import { detailOf } from "./api";
import { useEffect, useRef, type ReactNode } from "react";

export function Dialog(props: {
  title: string;
  /** One sentence under the title. */
  lead?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      className={props.wide ? "wide" : ""}
      onClose={props.onClose}
      onCancel={(event) => {
        // In an editor, Escape closes lists and searches, not the window around it.
        if (document.activeElement?.closest(".cm-editor")) event.preventDefault();
      }}
      aria-label={props.title}
    >
      <div className="dhead">
        <h2>{props.title}</h2>
        {props.lead && <p className="dim">{props.lead}</p>}
      </div>
      {props.children}
    </dialog>
  );
}

export function Problem({ text }: { text: string }) {
  const more = detailOf(text);
  return text ? (
    <div className="error" role="alert">
      <p>{text}</p>
      {more && (
        <details className="more-detail">
          <summary>Show details</summary>
          <pre>{more}</pre>
        </details>
      )}
    </div>
  ) : null;
}
