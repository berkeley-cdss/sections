import { useCallback, useRef, useState } from "react";
import type { AttendanceStatusType, ID } from "./models";
import useSectionAPI from "./useSectionAPI";

type Status = AttendanceStatusType | null;

export type AttendanceQueue = {
  // Set one student's status in a session, showing it at once.
  mark: (sessionId: ID, email: string, status: Status) => void;
  // Send set_attendance's arguments in turn with the other changes, e.g. to
  // add several students to a session.
  send: (args: { [key: string]: unknown }) => Promise<void>;
  // The status to show: the one last clicked, until its request is answered,
  // otherwise the one the server last sent.
  statusOf: (sessionId: ID, email: string, saved: Status) => Status;
};

/**
 * A section page's attendance changes, shown as soon as they're made and sent
 * to the server one at a time, in the order they were made.
 *
 * A TA clicks through a roster faster than the server answers. Waiting for each
 * answer before showing the click made every click feel slow, and sent all at
 * once, answers could come back out of order: one read before a later click was
 * saved would show the earlier status again. Sent in turn, each answer includes
 * every change made before it. If a request fails, useAPI shows the error and
 * the student's status goes back to what the server last sent.
 */
export default function useAttendanceQueue(): AttendanceQueue {
  const setAttendance = useSectionAPI("set_attendance");
  // Statuses clicked whose requests haven't been answered, by sessionKey.
  const [pending, setPending] = useState<ReadonlyMap<string, Status>>(
    new Map(),
  );
  const queue = useRef<Promise<void>>(Promise.resolve());
  // The latest click for each student and session, so an earlier click's answer
  // doesn't end a later one's pending status.
  const latest = useRef(new Map<string, number>());
  const clicks = useRef(0);

  const send = useCallback(
    (args: { [key: string]: unknown }) => {
      const sent = queue.current.then(() => setAttendance(args));
      // useAPI reports failures itself; the next change goes ahead regardless.
      queue.current = sent.catch(() => {});
      return sent;
    },
    [setAttendance],
  );

  const mark = useCallback(
    (sessionId: ID, email: string, status: Status) => {
      const key = sessionKey(sessionId, email);
      const click = ++clicks.current;
      latest.current.set(key, click);
      setPending((current) => new Map(current).set(key, status));
      send({ session_id: sessionId, students: email, status }).finally(() => {
        if (latest.current.get(key) !== click) {
          return;
        }
        latest.current.delete(key);
        setPending((current) => {
          const next = new Map(current);
          next.delete(key);
          return next;
        });
      });
    },
    [send],
  );

  const statusOf = useCallback(
    (sessionId: ID, email: string, saved: Status) => {
      const key = sessionKey(sessionId, email);
      return pending.has(key) ? (pending.get(key) ?? null) : saved;
    },
    [pending],
  );

  return { mark, send, statusOf };
}

function sessionKey(sessionId: ID, email: string): string {
  return `${sessionId} ${email}`;
}
