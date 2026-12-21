import * as React from "react";

// Opens or closes the Sync bCourses Students dialog. It's kept above the pages,
// since a sync goes on after its admin has gone to another one.
export default React.createContext<(show: boolean) => void>(() => {});
