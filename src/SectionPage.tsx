import "bootstrap/dist/css/bootstrap.css";
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import * as React from "react";
import Col from "react-bootstrap/Col";
import Tab from "react-bootstrap/Tab";
import Tabs from "react-bootstrap/Tabs";

import Container from "react-bootstrap/Container";
import Row from "react-bootstrap/Row";
import { Link, Navigate } from "react-router-dom";
import type { ID, SectionDetails } from "./models";
import SectionJoinCallButtons from "./SectionJoinCallButtons";
import SectionAttendance from "./SectionAttendance";
import SectionRoster from "./SectionRoster";
import SectionTabSettings from "./SectionTabSettings";
import SectionStateContext from "./SectionStateContext";
import SectionCard from "./SectionCard";
import StateContext from "./StateContext";
import Tags from "./Tags";
import useSectionAPI from "./useSectionAPI";

type Props = {
  id: ID;
};

export default function SectionPage({ id }: Props): React.ReactNode {
  const state = useContext(StateContext);
  const isStaff = state.currentUser?.isStaff === true;

  const [section, setSection] = useState<SectionDetails | null>(null);
  // The section that couldn't be loaded, e.g. one that was deleted; the error
  // at the top of the page says why.
  const [failedId, setFailedId] = useState<ID | null>(null);

  // The section this page is for, and the last one shown. A late answer for a
  // section the page has since moved on from is ignored, so it can't stand in
  // for the current one, and comparing the two tells a failed load from a slow one.
  const wantedId = useRef<ID | null>(null);
  const shownId = useRef<ID | null>(null);
  const showSection = useCallback((loadedSection: SectionDetails) => {
    if (loadedSection.id !== wantedId.current) {
      return;
    }
    shownId.current = loadedSection.id;
    setFailedId(null);
    setSection(loadedSection);
  }, []);
  const fetchSection = useSectionAPI("fetch_section", showSection);

  useEffect(() => {
    // Students are sent home below; the server would refuse them anyway.
    if (!isStaff) {
      return;
    }
    let current = true;
    wantedId.current = id;
    shownId.current = null;
    fetchSection({ section_id: id }).then(() => {
      if (current && shownId.current !== id) {
        setFailedId(id);
      }
    });
    return () => {
      current = false;
    };
  }, [id, isStaff, fetchSection]);

  if (!isStaff) {
    return <Navigate to="/" replace />;
  }

  if (failedId === id) {
    return (
      <Container className="my-4">
        <h1 className="h3">Couldn&apos;t open section</h1>
        <Link to="/" className="btn btn-primary">
          Back to course home
        </Link>
      </Container>
    );
  }

  if (section == null) {
    return null;
  }

  return (
    // Through showSection, so a late answer for a section left since (e.g. its
    // queued attendance changes) doesn't replace the one now shown.
    <SectionStateContext.Provider value={{ ...section, updateState: showSection }}>
      <Container>
        <br />
        <Row>
          <Col>
            <h1>
              Section #{section.id}
              <Tags tags={section.tags} />
            </h1>
            <p>
              <SectionJoinCallButtons section={section} />
            </p>
            <div className="mb-3">
              <SectionCard section={section} />
            </div>
          </Col>
        </Row>
        <Tabs transition={false}>
          <Tab eventKey={section.id} title={`${section.name} Attendance`} key={section.id}>
            <SectionAttendance section={section} />
          </Tab>
          <Tab eventKey="roster" title="Roster">
            <SectionRoster section={section} />
          </Tab>
          {state.currentUser?.isAdmin ? (
            <Tab eventKey="settings" title="Settings">
              <SectionTabSettings section={section} />
            </Tab>
          ) : null}
        </Tabs>
      </Container>
    </SectionStateContext.Provider>
  );
}
