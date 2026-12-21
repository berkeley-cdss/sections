import {
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import Alert from "react-bootstrap/Alert";
import Button from "react-bootstrap/Button";
import Modal from "react-bootstrap/Modal";
import Spinner from "react-bootstrap/Spinner";
import MessageContext from "./MessageContext";
import useAPI from "./useAPI";
import useStateAPI from "./useStateAPI";

type Props = {
  show: boolean;
  onClose: () => void;
};

// What a sync would change, or did.
type SyncChanges = {
  added: Array<string>;
  removed: Array<string>;
  updated: Array<string>;
  conflicts: Array<string>;
  skipped: Array<string>;
  no_email: Array<string>;
};

function EmailList({
  title,
  emails,
  open = false,
}: {
  title: string;
  emails: Array<string>;
  open?: boolean;
}) {
  if (emails.length === 0) {
    return null;
  }
  return (
    <details className="mb-2" open={open}>
      <summary>{title}</summary>
      <ul className="mb-0 text-break">
        {emails.map((email, i) => (
          // Names, unlike emails, can repeat.
          <li key={`${i}-${email}`}>{email}</li>
        ))}
      </ul>
    </details>
  );
}

function ChangeLists({
  changes,
  done,
}: {
  changes: SyncChanges;
  done: boolean;
}) {
  const { added, removed, updated, conflicts, skipped, no_email } = changes;
  const wont = done ? "weren\u2019t" : "won\u2019t be";
  return (
    <>
      <EmailList
        title={`Students ${done ? "added" : "to add"} (${added.length})`}
        emails={added}
      />
      <EmailList
        title={`Students ${done ? "removed" : "to remove"} (${removed.length})`}
        emails={removed}
      />
      <EmailList
        title={`Emails ${done ? "updated" : "to update"} (${updated.length})`}
        emails={updated}
      />
      {conflicts.length > 0 && (
        <>
          <p className="mt-3 mb-1">
            {conflicts.length} students&rsquo; emails {wont} updated, because
            their new email on bCourses already belongs to someone else in
            Sections. Each one says what to do.
          </p>
          {/* Open once they're what's left to do. */}
          <EmailList
            title={`Emails not updated (${conflicts.length})`}
            emails={conflicts}
            open={done}
          />
        </>
      )}
      {skipped.length > 0 && (
        <>
          <p className="mt-3 mb-1">
            {skipped.length} students on the bCourses roster {wont} added. Their
            email already belongs to someone in Sections with a different
            bCourses account, so Sections can&rsquo;t tell whether they&rsquo;re
            the same person. Contact the Sections maintainers to sort these out.
          </p>
          <EmailList
            title={`Students not added (${skipped.length})`}
            emails={skipped}
          />
        </>
      )}
      {no_email.length > 0 && (
        <>
          <p className="mt-3 mb-1">
            {no_email.length} students on the bCourses roster {wont} added
            because bCourses didn&rsquo;t share their email, which Sections
            needs for everyone. This is usually because they haven&rsquo;t
            accepted their bCourses invitation yet; sync again once they have.
          </p>
          <EmailList
            title={`Students without an email (${no_email.length})`}
            emails={no_email}
          />
        </>
      )}
    </>
  );
}

const summary = ({ added, removed, updated }: SyncChanges) =>
  `Added ${added.length} and removed ${removed.length} students, and updated ${updated.length} emails.`;

// The dialog may have been scrolled down its lists, which the result replaces.
const showFromTop = (result: HTMLElement | null) =>
  result?.closest(".modal")?.scrollTo({ top: 0, behavior: "instant" });

const scrollIntoView = (error: HTMLElement | null) =>
  error?.scrollIntoView({ block: "nearest", behavior: "instant" });

// For the page's message, which doesn't list who was left out.
const leftOut = ({ conflicts, skipped, no_email }: SyncChanges) => {
  const students = skipped.length + no_email.length;
  return (
    (students > 0 ? ` ${students} students weren’t added.` : "") +
    (conflicts.length > 0 ? ` ${conflicts.length} emails weren’t updated.` : "")
  );
};

// Rendered above the pages, so it lasts as long as the app (ShowSyncContext).
export default function SyncBcoursesModal({ show, onClose }: Props) {
  // Errors are shown in the open dialog. If it isn't open, a sync's go to the
  // page, and a check's don't matter: opening the dialog checks again.
  const { pushMessage: pushPageMessage } = useContext(MessageContext);
  const [error, setError] = useState<string | null>(null);
  const open = useRef(false);
  const syncing = useRef(false);
  useEffect(() => {
    open.current = show;
  }, [show]);

  const dialogMessages = useMemo(
    () => ({
      pushMessage: (text: string) => {
        if (open.current) {
          // The first one, if checking again after a failed sync fails too.
          setError((current) => current ?? text);
        } else if (syncing.current) {
          pushPageMessage(text);
        }
      },
    }),
    [pushPageMessage],
  );
  const onSyncing = useCallback((value: boolean) => {
    syncing.current = value;
  }, []);
  // The dialog shows the result. If it isn't open, a message on whichever page
  // the admin is on says the sync is done.
  const onSynced = useCallback(
    (changes: SyncChanges) => {
      if (!open.current) {
        pushPageMessage(
          `${summary(changes)}${leftOut(changes)} For the details, open “Sync bCourses Students” on the Admin page.`,
          "success",
        );
      }
    },
    [pushPageMessage],
  );

  return (
    <MessageContext.Provider value={dialogMessages}>
      <SyncBcoursesDialog
        show={show}
        onClose={onClose}
        error={error}
        clearError={() => setError(null)}
        onSyncing={onSyncing}
        onSynced={onSynced}
      />
    </MessageContext.Provider>
  );
}

function SyncBcoursesDialog({
  show,
  onClose,
  error,
  clearError,
  onSyncing,
  onSynced,
}: Props & {
  error: string | null;
  clearError: () => void;
  onSyncing: (syncing: boolean) => void;
  onSynced: (changes: SyncChanges) => void;
}) {
  // One request at a time, even if the dialog is closed and reopened, so an
  // answer is always to the latest one.
  const [request, setRequest] = useState<"check" | "sync" | null>(null);
  const [preview, setPreview] = useState<SyncChanges | null>(null);
  // The last sync's, kept so that closing the dialog doesn't lose it.
  const [result, setResult] = useState<SyncChanges | null>(null);
  // Whether to show the result instead of the preview.
  const [synced, setSynced] = useState(false);

  // Set when the dialog is reopened during a check, which may have been
  // answered before something changed.
  const checkAgain = useRef(false);
  const succeeded = useRef(false);

  const fetchPreview = useAPI("preview_bcourses_sync", setPreview);
  const sync = useStateAPI(
    "sync_bcourses",
    useCallback(
      ({ custom }: { custom: { changes: SyncChanges } }) => {
        setResult(custom.changes);
        setSynced(true);
        succeeded.current = true;
        onSynced(custom.changes);
      },
      [onSynced],
    ),
  );

  const takeCheckAgain = () => {
    const again = checkAgain.current;
    checkAgain.current = false;
    if (again) {
      clearError(); // From the check that's out of date.
      setPreview(null);
    }
    return again;
  };

  const check = async () => {
    setPreview(null);
    setRequest("check");
    do {
      await fetchPreview();
    } while (takeCheckAgain());
    setRequest(null);
  };

  const onShow = () => {
    if (request === "sync") {
      return; // Still going since the dialog was last open.
    }
    clearError();
    setSynced(false);
    if (request === "check") {
      checkAgain.current = true;
    } else {
      check();
    }
  };

  const onSync = async () => {
    clearError();
    succeeded.current = false;
    setRequest("sync");
    onSyncing(true);
    await sync();
    onSyncing(false);
    if (succeeded.current) {
      setRequest(null);
    } else {
      // The sync may have gone through even so, e.g. if the connection dropped
      // before its answer, so the preview may be out of date.
      await check();
    }
  };

  const unchanged =
    preview != null &&
    preview.added.length === 0 &&
    preview.removed.length === 0 &&
    preview.updated.length === 0;

  return (
    <Modal show={show} onShow={onShow} onHide={onClose}>
      <Modal.Header closeButton>
        <Modal.Title>Sync bCourses Students</Modal.Title>
      </Modal.Header>
      <Modal.Body>
        {synced && result != null ? (
          <div ref={showFromTop}>
            <Alert variant="success">{summary(result)}</Alert>
            <ChangeLists changes={result} done />
          </div>
        ) : (
          <>
            <p>
              Makes this course&rsquo;s students match its bCourses roster,
              including students who haven&rsquo;t accepted their invitation
              yet. Students no longer on the roster are removed from the course
              and its sections; their attendance records are kept. Students
              whose email has changed on bCourses get their new email. Staff
              aren&rsquo;t changed. This may take a minute to load.
            </p>
            {request === "check" ? (
              <div role="status" aria-live="polite">
                <Spinner animation="border" size="sm" className="me-2" />
                Checking bCourses&hellip;
              </div>
            ) : preview == null ? (
              <p className="mb-0">Couldn&rsquo;t check bCourses.</p>
            ) : (
              <>
                <p>
                  {unchanged
                    ? "This course's students already match bCourses."
                    : `This will add ${preview.added.length} and remove ${preview.removed.length} students, and update ${preview.updated.length} emails.`}
                </p>
                <ChangeLists changes={preview} done={false} />
              </>
            )}
            {result != null && (
              <details className="mt-3 pt-3 border-top">
                <summary>Your last sync</summary>
                <p className="mt-2">{summary(result)}</p>
                <ChangeLists changes={result} done />
              </details>
            )}
          </>
        )}
      </Modal.Body>
      {/* Next to the Sync button, to be in view after it's clicked however long
          the lists above are. */}
      {error != null && (
        <div className="px-3" ref={scrollIntoView}>
          <Alert variant="danger">{error}</Alert>
        </div>
      )}
      <Modal.Footer>
        {!synced && (
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
        )}
        <Button
          variant={synced ? "primary" : "danger"}
          onClick={synced ? onClose : onSync}
          disabled={
            !synced && (preview == null || unchanged || request != null)
          }
        >
          {synced ? "Close" : request === "sync" ? "Syncing\u2026" : "Sync"}
        </Button>
      </Modal.Footer>
    </Modal>
  );
}
