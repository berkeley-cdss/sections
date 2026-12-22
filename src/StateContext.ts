import * as React from "react";

import type { State } from "./models";

export default React.createContext<
  State & {
    updateState: (state: State) => void;
  }
>({
  course: "",
  config: {
    showLab: true,
    showDiscussion: true,
    showTutoring: true,
    canStudentsJoinLab: true,
    canStudentsChangeLab: true,
    canTutorsChangeLab: true,
    canTutorsReassignLab: true,
    canStudentsJoinDiscussion: true,
    canStudentsChangeDiscussion: true,
    canTutorsChangeDiscussion: true,
    canTutorsReassignDiscussion: true,
    canStudentsJoinTutoring: true,
    canStudentsChangeTutoring: true,
    canTutorsChangeTutoring: true,
    canTutorsReassignTutoring: true,
    blockRejoinLab: false,
    blockRejoinDiscussion: false,
    blockRejoinTutoring: false,
    rejoinBlockHours: 48,
    message: "",
    staffUrl: null,
  },
  currentUser: null,
  serviceAccountEmail: null,
  termStart: null,
  rejoinBlockedUntil: {},
  sections: [],
  taughtSections: [],
  enrolledSections: [],
  updateState: () => {},
});
