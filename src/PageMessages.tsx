import { useEffect, useRef } from "react";
import Button from "react-bootstrap/Button";
import { useLocation } from "react-router-dom";
import type { Message } from "./MessageContext";
import Messages from "./Messages";

// How long messages other than errors show. Errors stay until they're closed,
// so that no one misses one.
const SHOW_MS = 30_000;
// One that's shown for less than this may not have been read yet.
const NEW_MS = 5000;
const TICK_MS = 500;

// Whether someone may be reading the messages or about to click one, or can't
// see them: they're behind open dialogs. Looked up rather than kept from
// events, which don't say when the message under the mouse is removed.
const isPaused = (list: HTMLElement) =>
  document.hidden ||
  list.matches(":hover") ||
  list.contains(document.activeElement) ||
  document.querySelector('[aria-modal="true"]') != null;

type Props = {
  messages: Array<Message>;
  onDismiss: (id: number) => void;
  onClear: () => void;
};

// The page's messages, over its top right corner.
export default function PageMessages({ messages, onDismiss, onClear }: Props) {
  const list = useRef<HTMLDivElement>(null);
  // How long each message has shown, by id, not counting pauses.
  const shownMs = useRef(new Map<number, number>());

  // One clock for all of them, so that while it's paused none goes away and
  // moves the others.
  useEffect(() => {
    const timed = messages.filter((message) => message.variant !== "danger");
    if (timed.length === 0) {
      return;
    }
    const interval = setInterval(() => {
      if (list.current == null || isPaused(list.current)) {
        return;
      }
      for (const { id } of timed) {
        const ms = (shownMs.current.get(id) ?? 0) + TICK_MS;
        shownMs.current.set(id, ms);
        if (ms >= SHOW_MS) {
          onDismiss(id);
        }
      }
    }, TICK_MS);
    return () => clearInterval(interval);
  }, [messages, onDismiss]);

  // When the page changes, clear the messages from before. Errors and new ones
  // stay: they may be about something other than the page being left, such as an
  // import or a bCourses sync that went on after its dialog closed.
  const { pathname } = useLocation();
  const lastPathname = useRef(pathname);
  useEffect(() => {
    if (pathname === lastPathname.current) {
      return;
    }
    lastPathname.current = pathname;
    for (const { id, variant } of messages) {
      if (variant !== "danger" && (shownMs.current.get(id) ?? 0) >= NEW_MS) {
        onDismiss(id);
      }
    }
  }, [pathname, messages, onDismiss]);

  return (
    <div className="page-messages">
      <div className="page-messages-list" ref={list}>
        <Messages messages={messages} onDismiss={onDismiss} />
        {/* Below the messages and at the left, so that it's never where a message's
            X just was, as someone clicks it. */}
        {messages.length > 1 && (
          <Button variant="secondary" size="sm" className="page-messages-clear" onClick={onClear}>
            Clear all
          </Button>
        )}
      </div>
    </div>
  );
}
