import { useCallback, useEffect, useRef, useState } from "react";
import * as React from "react";
import Button from "react-bootstrap/Button";
import Container from "react-bootstrap/Container";

import Nav from "react-bootstrap/Nav";
import Navbar from "react-bootstrap/Navbar";
import NavDropdown from "react-bootstrap/NavDropdown";
import Spinner from "react-bootstrap/Spinner";
import { BrowserRouter as Router, Link, Route, Routes, useLocation, useParams } from "react-router-dom";
import LabPage from "./LabPage";
import DiscPage from "./DiscPage";
import TutoringPage from "./TutoringPage";
import AdminPage from "./AdminPage";
import COURSE_BASE from "./coursePath";
import HistoryPage from "./HistoryPage";
import MainPage from "./MainPage";

import "bootstrap/dist/css/bootstrap.css";
import MessageContext, { addMessage, newMessage, type Message, type MessageVariant } from "./MessageContext";
import Messages from "./Messages";
import PageMessages from "./PageMessages";
import type { ID, Section, State } from "./models";
import nullThrows from "./nullThrows";
import SectionPage from "./SectionPage";
import ShowSyncContext from "./ShowSyncContext";
import StateContext from "./StateContext";
import SyncBcoursesModal from "./SyncBcoursesModal";
import useAPI from "./useStateAPI";

function UserHistoryRoute() {
  const { id } = useParams();
  return <HistoryPage userID={nullThrows(id)} />;
}

function SectionRoute() {
  const { id } = useParams();
  return <SectionPage id={nullThrows(id)} />;
}

// A message this new may not have been read yet when the page changes.
const NEW_MESSAGE_MS = 5000;

export default function App(): React.ReactNode {
  const [messages, setMessages] = useState<Array<Message>>([]);

  const pushMessage = useCallback(
    (text: string, variant?: MessageVariant) =>
      setMessages((currMessages) => addMessage(currMessages, newMessage(text, variant))),
    []
  );

  const dismissMessage = useCallback(
    (id: number) => setMessages((currMessages) => currMessages.filter((message) => message.id !== id)),
    []
  );
  const clearMessages = useCallback(() => setMessages([]), []);
  const clearOldMessages = useCallback(
    () =>
      setMessages((currMessages) =>
        currMessages.filter(({ variant, sentAt }) => variant === "danger" || Date.now() - sentAt < NEW_MESSAGE_MS)
      ),
    []
  );

  return (
    <MessageContext.Provider value={{ pushMessage }}>
      {/* Below the provider so that its own API calls, including the first load, can show their errors. */}
      <CourseApp
        messages={messages}
        dismissMessage={dismissMessage}
        clearMessages={clearMessages}
        clearOldMessages={clearOldMessages}
      />
    </MessageContext.Provider>
  );
}

type CourseAppProps = {
  messages: Array<Message>;
  dismissMessage: (id: number) => void;
  clearMessages: () => void;
  clearOldMessages: () => void;
};

// Clears the messages from before when the page changes. Errors stay until
// they're closed, and new messages stay until their time is up: they may be about
// something other than the page being left, such as an import or a bCourses sync
// that went on after its dialog closed.
function ClearMessagesOnNavigation({ clearOldMessages }: { clearOldMessages: () => void }) {
  const { pathname } = useLocation();
  const lastPathname = useRef(pathname);
  useEffect(() => {
    if (pathname !== lastPathname.current) {
      lastPathname.current = pathname;
      clearOldMessages();
    }
  }, [pathname, clearOldMessages]);
  return null;
}

function CourseApp({
  messages,
  dismissMessage,
  clearMessages,
  clearOldMessages,
}: CourseAppProps): React.ReactNode {
  const [state, setState] = useState<State | null>(null);
  const [showSync, setShowSync] = useState(false);

  const updateState = (newState: State) => {
    // preserve ordering of sections, if possible
    if (state == null || newState.sections.length !== state?.sections.length) {
      setState(newState);
      return;
    }
    const sections: Array<Section> = Array(newState.sections.length);
    const lookup = new Map<ID, number>();
    state.sections.forEach((section, i) => lookup.set(section.id, i));
    let ok = true;
    newState.sections.forEach((section) => {
      const i = lookup.get(section.id);
      if (i == null) {
        ok = false;
        return;
      }
      sections[i] = section;
    });
    if (ok) {
      newState.sections = sections;
    }
    setState(newState);
  };

  const refreshState = useAPI("refresh_state", updateState);

  // Load the course once. refreshState changes on every render (updateState
  // does), and a failed load re-renders to show its error, so loading whenever
  // state is null would retry forever.
  const loadRequested = useRef(false);
  useEffect(() => {
    if (!loadRequested.current) {
      loadRequested.current = true;
      refreshState();
    }
  }, [refreshState]);

  if (state == null && messages.length > 0) {
    // The first load failed; its error is in messages.
    return (
      <Container className="my-5">
        <h2 className="h4">Couldn&apos;t load Sections</h2>
        {/* Not dismissible: dismissing the error would bring back the spinner. */}
        <Messages messages={messages} />
        <Button onClick={() => window.location.reload()}>Reload</Button>
      </Container>
    );
  }

  if (state == null) {
    return (
      <div
        className="d-flex flex-column align-items-center justify-content-center text-info"
        style={{ minHeight: "100vh" }}
        role="status"
        aria-live="polite"
      >
        <Spinner animation="border" className="mb-3" />
        <span>Loading sections&hellip;</span>
      </div>
    );
  }

  return (
    <Router basename={COURSE_BASE}>
      <Navbar className="navbar-sections" variant="dark" expand="md">
        <Container fluid>
          <Navbar.Brand as={Link} to="/">
            <b>{state.course}</b> Sections
          </Navbar.Brand>
          <Navbar.Toggle aria-controls="navbar" />
          <Navbar.Collapse id="navbar">
            {/* The brand links to the course's home page. */}
            <Nav className="me-auto">
              {state.currentUser?.isStaff === false && (
                <Link to="/history" className="nav-link active">
                  History
                </Link>
              )}
              {state.config.staffUrl && (
                <Nav.Link href={state.config.staffUrl} target="_blank" rel="noopener noreferrer" active>
                  Staff
                </Nav.Link>
              )}
              {state.config.showLab && (
                <Link to="/lab" className="nav-link active">
                  Lab
                </Link>
              )}
              {state.config.showDiscussion && (
                <Link to="/disc" className="nav-link active">
                  Discussion
                </Link>
              )}
              {state.config.showTutoring && (
                <Link to="/tutoring" className="nav-link active">
                  Tutoring
                </Link>
              )}
              {state.currentUser?.isAdmin === true && (
                <Link to="/admin" className="nav-link active">
                  Admin
                </Link>
              )}
            </Nav>
            <Nav className="me-sm-2">
              {/* Outside the course's router: the server-rendered list of offerings. */}
              <Nav.Link href="/offerings" active>
                Offerings
              </Nav.Link>
              {state.currentUser != null ? (
                <NavDropdown title={state.currentUser.name} active align="end">
                  {/* A form post, so other sites can't sign users out with a link. */}
                  <form method="post" action="/logout/">
                    <NavDropdown.Item as="button" type="submit">
                      Log out
                    </NavDropdown.Item>
                  </form>
                </NavDropdown>
              ) : null}
            </Nav>
          </Navbar.Collapse>
        </Container>
      </Navbar>
      <ClearMessagesOnNavigation clearOldMessages={clearOldMessages} />
      <main>
        {messages.length > 0 && (
          <PageMessages messages={messages} onDismiss={dismissMessage} onClear={clearMessages} />
        )}
        <StateContext.Provider value={{ ...state, updateState }}>
          <Routes>
            <Route path="/" element={<MainPage />} />
            <Route path="/history" element={<HistoryPage />} />
            <Route path="/user/:id" element={<UserHistoryRoute />} />
            <Route path="/lab" element={<LabPage />} />
            <Route path="/disc" element={<DiscPage />} />
            <Route path="/tutoring" element={<TutoringPage />} />
            <Route
              path="/admin"
              element={
                <ShowSyncContext.Provider value={setShowSync}>
                  <AdminPage />
                </ShowSyncContext.Provider>
              }
            />
            <Route path="/section/:id" element={<SectionRoute />} />
            <Route path="*" element={<Container>Error: Page not found</Container>} />
          </Routes>
          <SyncBcoursesModal show={showSync} onClose={() => setShowSync(false)} />
        </StateContext.Provider>
      </main>
    </Router>
  );
}
