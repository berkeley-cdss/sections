import {
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import Button from "react-bootstrap/Button";
import Modal from "react-bootstrap/Modal";
import Spinner from "react-bootstrap/Spinner";
import MessageContext, {
  newMessage,
  type Message,
  type MessageVariant,
} from "./MessageContext";
import Messages from "./Messages";
import useAPI from "./useAPI";
import useStateAPI from "./useStateAPI";

type Props = {
  show: boolean;
  onClose: () => void;
};

type Preview = {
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
}: {
  title: string;
  emails: Array<string>;
}) {
  if (emails.length === 0) {
    return null;
  }
  return (
    <details className="mb-2">
      <summary>{title}</summary>
      <ul className="mb-0">
        {emails.map((email, i) => (
          // Names, unlike emails, can repeat.
          <li key={`${i}-${email}`}>{email}</li>
        ))}
      </ul>
    </details>
  );
}

export default function SyncBcoursesModal({ show, onClose }: Props) {
  // Each opening is a new dialog, so that a late answer to a request from an
  // earlier one can't show up in it.
  const [opening, setOpening] = useState(0);
  const [prevShow, setPrevShow] = useState(show);
  if (show !== prevShow) {
    setPrevShow(show);
    if (show) {
      setOpening(opening + 1);
    }
  }
  // Kept across openings: a sync goes on after its dialog is closed.
  const [syncing, setSyncing] = useState(false);
  return (
    <SyncBcoursesOpening
      key={opening}
      show={show}
      onClose={onClose}
      syncing={syncing}
      setSyncing={setSyncing}
    />
  );
}

type OpeningProps = Props & {
  syncing: boolean;
  setSyncing: (syncing: boolean) => void;
};

function SyncBcoursesOpening({ onClose, ...props }: OpeningProps) {
  // Errors and the result, which can list many students, are shown in the
  // dialog. Ones that arrive after it's closed, or after leaving the page it's
  // on, go to the page.
  const { pushMessage: pushPageMessage } = useContext(MessageContext);
  const [messages, setMessages] = useState<Array<Message>>([]);
  const open = useRef(true);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);
  const dialogMessages = useMemo(
    () => ({
      pushMessage: (text: string, variant?: MessageVariant) =>
        open.current
          ? setMessages([newMessage(text, variant)])
          : pushPageMessage(text, variant),
    }),
    [pushPageMessage],
  );
  return (
    <MessageContext.Provider value={dialogMessages}>
      <SyncBcoursesDialog
        {...props}
        onClose={() => {
          open.current = false;
          onClose();
        }}
        messages={messages}
        clearMessages={() => setMessages([])}
      />
    </MessageContext.Provider>
  );
}

// The dialog may have been scrolled down its lists, which the result replaces.
const showFromTop = (result: HTMLElement | null) =>
  result?.closest(".modal")?.scrollTo({ top: 0, behavior: "instant" });

const scrollIntoView = (errors: HTMLElement | null) =>
  errors?.scrollIntoView({ block: "nearest", behavior: "instant" });

function SyncBcoursesDialog({
  show,
  onClose,
  syncing,
  setSyncing,
  messages,
  clearMessages,
}: OpeningProps & {
  messages: Array<Message>;
  clearMessages: () => void;
}) {
  const { pushMessage } = useContext(MessageContext);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [loading, setLoading] = useState(false);
  const [synced, setSynced] = useState(false);

  const fetchPreview = useAPI("preview_bcourses_sync", setPreview);
  const sync = useStateAPI(
    "sync_bcourses",
    useCallback(
      ({ custom }: { custom: { message?: string | null } }) => {
        setSynced(true);
        pushMessage(custom.message ?? "Synced.", "success");
      },
      [pushMessage],
    ),
  );

  const loadPreview = () => {
    setLoading(true);
    fetchPreview().finally(() => setLoading(false));
  };

  const onSync = async () => {
    clearMessages();
    setSyncing(true);
    await sync();
    setSyncing(false);
  };

  const unchanged =
    preview != null &&
    preview.added.length === 0 &&
    preview.removed.length === 0 &&
    preview.updated.length === 0;

  return (
    <Modal show={show} onShow={loadPreview} onHide={onClose}>
      <Modal.Header closeButton>
        <Modal.Title>Sync bCourses Students</Modal.Title>
      </Modal.Header>
      <Modal.Body>
        {synced ? (
          <div ref={showFromTop}>
            <Messages messages={messages} />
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
            {loading ? (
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
                <EmailList
                  title={`Students to add (${preview.added.length})`}
                  emails={preview.added}
                />
                <EmailList
                  title={`Students to remove (${preview.removed.length})`}
                  emails={preview.removed}
                />
                <EmailList
                  title={`Emails to update (${preview.updated.length})`}
                  emails={preview.updated}
                />
                {preview.conflicts.length > 0 && (
                  <>
                    <p className="mt-3 mb-1">
                      {preview.conflicts.length} students&rsquo; emails
                      won&rsquo;t be updated, because their new email on
                      bCourses already belongs to someone else in Sections. Each
                      one says what to do.
                    </p>
                    <EmailList
                      title={`Emails not updated (${preview.conflicts.length})`}
                      emails={preview.conflicts}
                    />
                  </>
                )}
                {preview.skipped.length > 0 && (
                  <>
                    <p className="mt-3 mb-1">
                      {preview.skipped.length} students on the bCourses roster
                      won&rsquo;t be added. Their email already belongs to
                      someone in Sections with a different bCourses account, so
                      Sections can&rsquo;t tell whether they&rsquo;re the same
                      person. Contact the Sections maintainers to sort these
                      out.
                    </p>
                    <EmailList
                      title={`Students not added (${preview.skipped.length})`}
                      emails={preview.skipped}
                    />
                  </>
                )}
                {preview.no_email.length > 0 && (
                  <>
                    <p className="mt-3 mb-1">
                      {preview.no_email.length} students on the bCourses roster
                      won&rsquo;t be added because bCourses didn&rsquo;t share
                      their email, which Sections needs for everyone. This is
                      usually because they haven&rsquo;t accepted their bCourses
                      invitation yet; sync again once they have.
                    </p>
                    <EmailList
                      title={`Students without an email (${preview.no_email.length})`}
                      emails={preview.no_email}
                    />
                  </>
                )}
              </>
            )}
          </>
        )}
      </Modal.Body>
      {/* Errors go next to the Sync button, to be in view after it's clicked
          however long the lists above are. */}
      {!synced && messages.length > 0 && (
        <div className="px-3" ref={scrollIntoView}>
          <Messages messages={messages} />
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
          disabled={!synced && (preview == null || unchanged || syncing)}
        >
          {synced ? "Close" : syncing ? "Syncing…" : "Sync"}
        </Button>
      </Modal.Footer>
    </Modal>
  );
}
