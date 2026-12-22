import moment from "moment-timezone";
import * as React from "react";
import Pronouns from "./Pronouns";

export type ID = string;
export type Time = number;

export type Person = {
  id: ID;
  name: string;
  email: string;
  isStaff: boolean;
  // As shared in bCourses; null if the person doesn't share them.
  pronouns?: string | null;
};

export type Section = {
  id: ID;
  staff: Person | null;
  students: Array<Person>;
  enrollmentCount?: number;
  description: string;
  capacity: number;
  tags: Array<string>;
  needsEnrollmentCode: boolean;
  canSelfEnroll: boolean;
  enrollmentCode: string | null;
  // formerly in slot
  name: string;
  startTime: Time;
  endTime: Time;
  callLink: string | null;
  location: string;
};

const AttendanceStatus = {
  present: "Present",
  excused: "Excused",
  absent: "Absent",
};

export { AttendanceStatus };

export type AttendanceStatusType = keyof typeof AttendanceStatus;

type Attendance = {
  student: Person;
  status: AttendanceStatusType;
};

export type Session = {
  id: ID;
  startTime: Time;
  attendances: Array<Attendance>;
};

type AttendanceDetails = Attendance & {
  section: Section | null;
  session: Session;
};

export type PersonDetails = Person & {
  isAdmin?: boolean;
  attendanceHistory: Array<AttendanceDetails>;
};

export type SectionDetails = Section & {
  sessions: Array<Session>;
};

export type CourseConfig = {
  // Whether the course uses the type of section, so the nav bar links to it.
  showLab: boolean;
  showDiscussion: boolean;
  showTutoring: boolean;
  canStudentsJoinLab: boolean;
  canStudentsChangeLab: boolean;
  canTutorsChangeLab: boolean;
  canTutorsReassignLab: boolean;
  canStudentsJoinDiscussion: boolean;
  canStudentsChangeDiscussion: boolean;
  canTutorsChangeDiscussion: boolean;
  canTutorsReassignDiscussion: boolean;
  canStudentsJoinTutoring: boolean;
  canStudentsChangeTutoring: boolean;
  canTutorsChangeTutoring: boolean;
  canTutorsReassignTutoring: boolean;
  // Whether students staff remove from a section of the type can't join one
  // on their own for rejoinBlockHours.
  blockRejoinLab: boolean;
  blockRejoinDiscussion: boolean;
  blockRejoinTutoring: boolean;
  rejoinBlockHours: number;
  message: string;
  // The course staff page linked in the nav bar, or null for no link.
  staffUrl: string | null;
};

export type State = {
  course: string;
  enrolledSections: Array<Section> | null;
  sections: Array<Section>;
  taughtSections: Array<Section>;
  currentUser: PersonDetails | null;
  // Signed out, the server sends only config.message and the show settings.
  config: CourseConfig;
  // Google account to share import spreadsheets with, if configured.
  serviceAccountEmail: string | null;
  // When the course's term started, in Unix seconds, if known.
  termStart: number | null;
  // For a student, each section type (e.g. "Lab") staff removed them from
  // and they can't join on their own yet, with when they may, in Unix seconds.
  rejoinBlockedUntil: Record<string, number>;
};

export const TZ = "America/Los_Angeles";

export function sectionTitle(section: Section | null | undefined): React.ReactElement {
  return section == null ? (
    <>Deleted Section</>
  ) : (
    <>
      {section.staff == null ? (
        "Unknown TA"
      ) : (
        <>
          {section.staff.name}
          <Pronouns of={section.staff} />
          &apos;s section
        </>
      )}{" "}
    </>
  );
}

// Matches check_can_edit on the server: a section's TA and the course's admins.
export function canEditSection(currentUser: PersonDetails | null | undefined, section: Section): boolean {
  return currentUser?.isAdmin === true || (currentUser != null && section.staff?.id === currentUser.id);
}

// When the student may join sections of this type on their own again, in
// Unix seconds, or null if they may now.
export function rejoinBlockedUntil(state: State, sectionName: string): number | null {
  const until = state.rejoinBlockedUntil?.[sectionName];
  return until != null && until * 1000 > Date.now() ? until : null;
}

// e.g. "Fri, Dec 18 at 3:05 PM", in Berkeley, as the server's messages say it.
export function berkeleyTime(seconds: number): string {
  return moment.unix(seconds).tz(TZ).format("ddd, MMM D [at] h:mm A");
}

export function getEnrollmentCount(section: Section): number {
  return section.enrollmentCount ?? section.students.length;
}

// The longest a term runs, in weeks: a semester's 15 weeks of classes, plus
// RRR and finals weeks, with room to spare.
export const TERM_WEEKS = 20;

// The section's first meeting at or after `after`. Sections are stored as
// their meeting in one week of 2021, and each later meeting is a whole number
// of weeks on, at the same time of day in Berkeley across daylight saving.
function meetingOnOrAfter(section: Pick<Section, "startTime">, after: moment.Moment) {
  const time = moment.unix(section.startTime).tz(TZ);
  // Jump to about the right week, then step past any daylight saving hour.
  time.add(Math.max(0, Math.floor(after.diff(time, "days") / 7)) * 7, "days");
  while (time.isBefore(after)) {
    time.add(7, "days");
  }
  return time;
}

export function nextSessionStartTime(section: Pick<Section, "startTime">, dayOffset: number = 0) {
  return meetingOnOrAfter(section, moment().add(dayOffset, "days")).local();
}

// The section's meetings this term that are over (by a day and a half), for
// adding a session that wasn't started. In Berkeley time, so each is labeled
// with the day the section met there, not the day it was in the browser. A term runs from `termStart` for at
// most TERM_WEEKS; without a term start, the last TERM_WEEKS.
export function sessionStartTimes(section: Section, termStart: number | null) {
  const over = moment().subtract(1.5, "days");
  const from = termStart != null ? moment.unix(termStart) : over.clone().subtract(TERM_WEEKS, "weeks");
  const until = moment.min(over, from.clone().add(TERM_WEEKS, "weeks"));
  const out = [];
  for (const time = meetingOnOrAfter(section, from); time.isBefore(until); time.add(7, "days")) {
    out.push(time.clone());
  }
  return out;
}

export function sectionInterval(section: Pick<Section, "startTime" | "endTime">): React.ReactElement {
  const isPT = moment.tz.guess() === TZ;
  const useLocalString = document.cookie
    .split("; ")
    .find((row) => row.startsWith("useLocal="));
  const useLocal = useLocalString && useLocalString.split("=")[1] === "true";

  const tz = useLocal ? moment.tz.guess() : TZ;

  const firstSectionStartTime = moment.unix(section.startTime).tz(tz);
  const startTime = nextSessionStartTime(section);
  const endTime = startTime
    .clone()
    .add(section.endTime - section.startTime, "seconds");
  return (
    <>
      {firstSectionStartTime.tz(tz).format("ddd")}{" "}
      {startTime.tz(tz).format("h:mma")} &rarr; {endTime.tz(tz).format("h:mma")}
      {!isPT && <> ({moment().tz(tz).format("z")})</>}
    </>
  );
}

export function getSectionStartTime(section: Section) {
  const time = moment.unix(section.startTime).tz(TZ);
  return time.format("hh:mma").replace("m", "");
}

export function getSectionEndTime(section: Section) {
  const time = moment.unix(section.endTime).tz(TZ);
  return time.format("hh:mma").replace("m", "");
}

export function getSectionDay(section: Section) {
  const time = moment.unix(section.startTime).tz(TZ);
  const dayCodes = ["M", "T", "W", "Th", "F"];
  const dayIndex = time.day() - 1;
  return dayCodes[dayIndex];
}

// Config flags are named per section type, e.g. canStudentsJoinLab or
// canTutorsChangeDiscussion, where the suffix is a section's name.
export function configAllows(
  config: CourseConfig,
  flag: "canStudentsJoin" | "canStudentsChange" | "canTutorsChange" | "canTutorsReassign",
  sectionName: string
): boolean {
  return (config as { [key: string]: unknown })[`${flag}${sectionName}`] === true;
}
