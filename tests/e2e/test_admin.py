"""A course admin changing the course's settings, and what students see as a result."""

import json
import time
import urllib.error
import urllib.request

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By

from server.models import CourseConfig, Section, User
from tests.browser import COURSE, LAB_ID, OFFERING, STUDENT, TEACHER


def config(database):
    with database() as session:
        return session.query(CourseConfig).filter_by(course=str(COURSE)).one()


def test_admin_links_the_staff_page_for_everyone(site, database):
    site.visit(f"{OFFERING}/admin", TEACHER)
    field = site.find('//input[@id="staff-url"]')
    field.send_keys("https://cs169a.org/staff/")
    site.click("Save", field.find_element(By.XPATH, ".."))
    site.wait(lambda: site.has_text("Staff page URL saved."))
    assert config(database).staff_url == "https://cs169a.org/staff/"

    site.visit(f"{OFFERING}/", STUDENT)
    staff = site.button("Staff")
    assert staff.get_attribute("href") == "https://cs169a.org/staff/"
    assert staff.get_attribute("target") == "_blank"


def test_admin_stops_students_joining_discussions(site, database):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Discussion", site.find('//*[@role="tablist"]'))
    row = site.find('//tr[contains(., "Should students be able to enroll in discussion sections?")]')
    row.find_element(By.CSS_SELECTOR, 'input[type="checkbox"]').click()
    site.settle()
    site.wait(lambda: config(database).can_students_join_disc is False)

    site.visit(f"{OFFERING}/disc", STUDENT)
    assert "Wheeler 150" in site.card("Wheeler 150").text
    assert not site.has_text("Join Section")


def test_admin_turns_section_types_off(site, database):
    message = "Course staff has not yet set up sections."
    site.visit(f"{OFFERING}/admin", TEACHER)

    def nav_links():
        return {link.text for link in site.driver.find_elements(By.CSS_SELECTOR, "nav a.nav-link")}

    def turn_off(title, noun):
        site.click(title, site.find('//*[@role="tablist"]'))
        row = site.find(f'//tr[contains(., "Does this course have {noun} sections?")]')
        row.find_element(By.CSS_SELECTOR, 'input[type="checkbox"]').click()
        site.wait(lambda: title not in nav_links())

    turn_off("Lab", "lab")
    turn_off("Discussion", "discussion")
    assert "Tutoring" in nav_links()
    site.visit(f"{OFFERING}/", STUDENT)
    assert "Tutoring" in nav_links() and not nav_links() & {"Lab", "Discussion"}
    assert not site.has_text(message)

    site.visit(f"{OFFERING}/admin", TEACHER)
    turn_off("Tutoring", "tutoring")
    for user in (TEACHER, STUDENT, None):
        site.visit(f"{OFFERING}/", user)
        assert not nav_links() & {"Lab", "Discussion", "Tutoring"}
        assert site.has_text(message)


def test_admin_confirms_letting_students_join_a_type_thats_off(site, database):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Discussion", site.find('//*[@role="tablist"]'))

    def switch(label):
        return site.find(f'//tr[contains(., "{label}")]').find_element(By.CSS_SELECTOR, 'input[type="checkbox"]')

    join = "Should students be able to enroll in discussion sections?"
    assert switch(join).is_selected()
    switch("Does this course have discussion sections?").click()
    site.wait(lambda: not switch(join).is_selected())
    assert config(database).can_students_join_disc is False

    def dialogs():
        return site.driver.find_elements(By.XPATH, '//*[@role="dialog"]')

    switch(join).click()
    dialog = site.find('//*[@role="dialog"]')
    assert "even though the section type is unavailable" in dialog.text and join in dialog.text
    site.click("Cancel", dialog)
    site.wait(lambda: not dialogs())
    assert not switch(join).is_selected()
    assert config(database).can_students_join_disc is False

    switch(join).click()
    site.click("Turn on anyway", site.find('//*[@role="dialog"]'))
    site.wait(lambda: not dialogs() and switch(join).is_selected())
    assert config(database).can_students_join_disc is True
    assert config(database).show_disc is False

    # Turning a setting off, or on for a type that's on, doesn't ask.
    switch(join).click()
    site.wait(lambda: config(database).can_students_join_disc is False)
    switch("Does this course have discussion sections?").click()
    site.wait(lambda: config(database).show_disc is True)
    site.settle()
    switch(join).click()
    site.wait(lambda: config(database).can_students_join_disc is True)
    assert not dialogs()


def test_admin_confirms_when_the_type_was_turned_off_since_the_page_loaded(site, database):
    def save(**settings):
        with database() as session:
            session.query(CourseConfig).filter_by(course=str(COURSE)).update(settings)
            session.commit()

    save(can_students_join_lab=False)
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Lab", site.find('//*[@role="tablist"]'))
    save(show_lab=False)  # as another admin would

    def switch():
        row = site.find('//tr[contains(., "Should students be able to enroll in lab sections?")]')
        return row.find_element(By.CSS_SELECTOR, 'input[type="checkbox"]')

    # Even a slow refresh finishes before the page asks, so it can't undo the confirmed change.
    site.driver.execute_script("""
        const fetch = window.fetch;
        window.fetch = async (url, ...args) => {
          const response = await fetch(url, ...args);
          if (url.endsWith("/refresh_state")) {
            await new Promise((resolve) => setTimeout(resolve, 1000));
            window.refreshed = true;
          }
          return response;
        };
    """)
    switch().click()
    dialog = site.find('//*[@role="dialog"]')
    assert site.driver.execute_script("return window.refreshed") is True
    assert "Lab sections are turned off" in dialog.text
    assert config(database).can_students_join_lab is False
    assert not switch().is_selected()
    # The page catches up: Lab leaves the nav bar.
    site.wait(lambda: not site.driver.find_elements(By.XPATH, '//nav//a[normalize-space()="Lab"]'))
    site.click("Turn on anyway", dialog)
    site.wait(lambda: switch().is_selected())
    assert config(database).can_students_join_lab is True


def test_a_switch_goes_back_when_its_change_isnt_saved(site, database):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Lab", site.find('//*[@role="tablist"]'))
    row = site.find('//tr[contains(., "Should students be able to enroll in lab sections?")]')
    switch = row.find_element(By.CSS_SELECTOR, 'input[type="checkbox"]')
    site.driver.execute_script("""
        const fetch = window.fetch;
        window.fetch = () => {
          window.fetch = fetch;
          return Promise.reject(new TypeError("offline"));
        };
    """)
    switch.click()
    site.wait(lambda: site.has_text("Couldn't reach Sections."))
    site.wait(switch.is_selected)
    assert config(database).can_students_join_lab is True

    # It still works afterwards, both ways.
    for value in (False, True):
        switch.click()
        site.wait(lambda: config(database).can_students_join_lab is value)
        site.settle()
        assert switch.is_selected() is value


def students(database):
    with database() as session:
        return {user.email for user in session.query(User).all() if str(COURSE) in user.student_offerings}


def test_admin_syncs_students_with_bcourses(site, database):
    # Dropped from the course in bCourses since being put in the lab.
    with database() as session:
        dropped = User(email="dropped@example.com", name="Dropped")
        dropped.set_role(str(COURSE), is_staff=False)
        dropped.sections.append(session.get(Section, LAB_ID))
        session.add(dropped)
        session.commit()

    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.click("Sync bCourses Students")
    dialog = site.find('//*[@role="dialog"]')
    # The fake Canvas lists three students in the course. Jimmy Xu is already
    # here, under an email that's since changed on bCourses.
    site.wait(lambda: "This will add 2 and remove 1 students, and update 1 emails." in dialog.text)
    assert students(database) == {"jimmyxu@example.com", "dropped@example.com"}

    site.click("Sync", dialog)
    # The result stays in the dialog, since it can list many students.
    site.wait(lambda: "Added 2 and removed 1 students, and updated 1 emails." in dialog.text)
    assert "This will add" not in dialog.text
    site.find('.//summary[.="Emails updated (1)"]', dialog).click()
    site.wait(lambda: "jimmyxu@example.com → jx@berkeley.edu" in dialog.text)
    site.find('.//*[contains(@class, "modal-footer")]/button[normalize-space()="Close"]', dialog).click()
    site.wait(lambda: not site.driver.find_elements(By.XPATH, '//*[@role="dialog"]'))
    assert students(database) == {"jx@berkeley.edu", "sharon@berkeley.edu", "angelaz8@berkeley.edu"}

    # Closing the dialog doesn't lose the result.
    site.click("Sync bCourses Students")
    dialog = site.find('//*[@role="dialog"]')
    site.wait(lambda: "This course's students already match bCourses." in dialog.text)
    site.find('.//summary[.="Your last sync"]', dialog).click()
    site.wait(lambda: "Added 2 and removed 1 students, and updated 1 emails." in dialog.text)
    with database() as session:
        assert [user.email for user in session.get(Section, LAB_ID).students] == ["jx@berkeley.edu"]


def test_admin_merges_a_student_imported_under_an_old_email(site, database):
    # Imported under an old email and put in the lab, then signed in as Jimmy
    # Xu after changing it.
    with database() as session:
        jimmy = session.query(User).filter_by(email="jimmyxu@example.com").one()
        jimmy.sections = []
        old = User(email="old-jimmy@example.com", name="Jimmy Xu")
        old.set_role(str(COURSE), is_staff=False)
        session.add(old)
        old.sections.append(session.get(Section, LAB_ID))
        session.commit()

    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.click("Merge Students")
    dialog = site.find('//*[@role="dialog"]')
    dialog.find_element(By.ID, "merge-from-email").send_keys("old-jimmy@example.com")
    dialog.find_element(By.ID, "merge-into-email").send_keys("jimmyxu@example.com")
    site.click("Merge", dialog)
    site.wait(lambda: site.has_text("Moved old-jimmy@example.com's sections and attendance in this course to "
                                    "jimmyxu@example.com and removed old-jimmy@example.com."))
    with database() as session:
        assert session.query(User).filter_by(email="old-jimmy@example.com").one_or_none() is None
        assert [user.email for user in session.get(Section, LAB_ID).students] == ["jimmyxu@example.com"]


def test_a_failed_merge_shows_why_in_the_dialog(site, database):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.click("Merge Students")
    dialog = site.find('//*[@role="dialog"]')
    dialog.find_element(By.ID, "merge-from-email").send_keys("nobody@example.com")
    dialog.find_element(By.ID, "merge-into-email").send_keys("jimmyxu@example.com")
    site.click("Merge", dialog)
    # Shown in the dialog, which stays open, rather than behind it.
    site.wait(lambda: "No one in Sections has the email nobody@example.com." in dialog.text)
    assert dialog.is_displayed()


def test_students_cannot_open_the_admin_page(site):
    site.visit(f"{OFFERING}/", STUDENT)
    assert not site.has_text("Admin")

    driver = site.visit(f"{OFFERING}/admin", STUDENT)
    site.wait(lambda: driver.current_url.rstrip("/") == f"{site.base_url}{OFFERING}")
    assert not site.has_text("Admin Settings")


def call_api(site, key, method, **body):
    request = urllib.request.Request(
        f"{site.base_url}{OFFERING}/api/sudo/{method}", data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.load(error)


def test_admin_makes_uses_rotates_and_revokes_an_api_key(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("API Keys", site.find('//*[@role="tablist"]'))
    site.find('//input[@id="api-key-name"]').send_keys("Attendance sync")
    site.click("Create key")
    key = site.find('//input[@aria-label="New API key"]').get_attribute("value")
    assert key.startswith("sections_")
    row = site.find('//tr[contains(., "Attendance sync")]')
    assert f"…{key[-4:]}" in row.text and "You" in row.text

    status, body = call_api(site, key, "refresh_state")
    assert status == 200 and body["data"]["currentUser"]["isAdmin"] is True

    site.click("Rotate", row)
    site.wait(lambda: site.find('//input[@aria-label="New API key"]').get_attribute("value") != key)
    new_key = site.find('//input[@aria-label="New API key"]').get_attribute("value")
    assert site.has_text("Your new key for “Attendance sync”")
    row = site.find('//tr[contains(., "Attendance sync")]')
    assert f"…{new_key[-4:]}" in row.text
    assert len(site.driver.find_elements(By.XPATH, '//tr[contains(., "Attendance sync")]')) == 1  # old key gone
    assert call_api(site, key, "refresh_state")[0] == 401
    assert call_api(site, new_key, "refresh_state")[0] == 200

    site.button("Revoke", row).click()  # not site.click, which can't wait behind the confirm dialog
    site.driver.switch_to.alert.accept()
    site.settle()
    site.wait(lambda: site.has_text("No one has an API key for this course."))
    status, body = call_api(site, new_key, "refresh_state")
    assert status == 401


def test_admin_finds_a_students_sections(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    field = site.find('//input[@id="student-search"]')
    field.send_keys("jimmy")
    site.click("Search", field.find_element(By.XPATH, ".."))
    site.wait(lambda: site.has_text("jimmyxu@example.com"))
    row = site.find('//tr[contains(., "jimmyxu@example.com")]')
    # In Yu Long's lab, and in no discussion yet.
    assert "Lab: Yu Long" in row.text
    assert "Soda 271" in row.text
    assert "Discussion: Floating" in row.text
    assert "Tutoring" not in row.text

    field.clear()
    field.send_keys("nobody")
    site.click("Search", field.find_element(By.XPATH, ".."))
    site.wait(lambda: site.has_text("No students match “nobody”."))


def test_copying_students_to_drop_says_when_there_are_none(site):
    # The seeded student has no tutoring absences. Before, this copied "" and said "Copied" in red.
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.click("Copy Students To Drop (Tutoring)")
    alert = site.find('//*[contains(@class, "alert")][contains(., "No students need to be dropped")]')
    assert "alert-info" in alert.get_attribute("class")


def test_messages_are_in_view_when_scrolled_down(site):
    size = site.driver.get_window_size()
    site.visit(f"{OFFERING}/admin", TEACHER)  # sign in before shrinking the window
    try:
        for width, height in [(1280, 600), (500, 600)]:
            site.driver.set_window_size(width, height)
            site.visit(f"{OFFERING}/admin", TEACHER)
            site.click("Roster Management", site.find('//*[@role="tablist"]'))
            button = site.button("Copy Students To Drop (Tutoring)")
            # Make sure the page is long enough to scroll its top out of view, whatever is on it.
            site.driver.execute_script("document.body.style.paddingBottom = '2000px';"
                                       "window.scrollTo({top: arguments[0].getBoundingClientRect().top - 150, "
                                       "behavior: 'instant'});", button)
            assert site.driver.execute_script("return window.scrollY") > 0
            button.click()
            alert = site.find('//*[@role="alert"][contains(., "No students need to be dropped")]')
            in_view = """
                const box = arguments[0].getBoundingClientRect();
                return window.scrollY > 0 && box.top >= 0 && box.left >= 0
                  && box.bottom <= window.innerHeight && box.right <= document.documentElement.clientWidth;
            """
            site.wait(lambda: site.driver.execute_script(in_view, alert))
            alert.find_element(By.CSS_SELECTOR, ".btn-close").click()
            site.wait(lambda: not site.has_text("No students need to be dropped"))
    finally:
        site.driver.set_window_size(size["width"], size["height"])


def test_messages_do_not_cover_the_header(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.click("Copy Students To Drop (Tutoring)")
    alert = site.find('//*[@role="alert"][contains(., "No students need to be dropped")]')
    header = site.driver.find_element(By.CSS_SELECTOR, ".navbar-sections")
    assert alert.rect["y"] >= header.rect["y"] + header.rect["height"]

    # The menu opens over the message. A click on something covered up fails.
    site.click("Oski Bear")
    site.click("Log out")
    site.wait(lambda: OFFERING not in site.driver.current_url)


def test_a_failed_sync_check_shows_why_in_the_dialog(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.driver.execute_cdp_cmd("Network.enable", {})
    site.driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": ["*preview_bcourses_sync*"]})
    try:
        site.click("Sync bCourses Students")
        dialog = site.find('//*[@role="dialog"]')
        site.wait(lambda: "Couldn't reach Sections." in dialog.text)
    finally:
        site.driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": []})


def test_messages_do_not_cover_dialogs_and_the_newest_is_first(site):
    size = site.driver.get_window_size()
    site.visit(f"{OFFERING}/admin", TEACHER)  # sign in before shrinking the window
    try:
        site.driver.set_window_size(500, 700)
        field = site.find('//input[@id="staff-url"]')
        field.send_keys("not a link")
        site.click("Save", field.find_element(By.XPATH, ".."))
        site.find('//*[@role="alert"]')
        # Not a real click: at this width the message covers the tab.
        site.driver.execute_script("arguments[0].click()", site.button("Roster Management"))
        button = site.button("Copy Students To Drop (Tutoring)")
        site.driver.execute_script("arguments[0].scrollIntoView({block: 'end', behavior: 'instant'});", button)
        button.click()
        site.wait(lambda: len(site.driver.find_elements(By.CSS_SELECTOR, ".page-messages .alert")) == 2)
        assert "No students need to be dropped" in site.find('//*[@role="alert"]').text

        site.driver.execute_script("arguments[0].click()", site.button("Merge Students"))
        dialog = site.find('//*[@role="dialog"]')
        # A click on something covered up fails.
        dialog.find_element(By.CSS_SELECTOR, ".modal-header .btn-close").click()
        site.wait(lambda: not site.driver.find_elements(By.XPATH, '//*[@role="dialog"]'))
    finally:
        site.driver.set_window_size(size["width"], size["height"])


# Holds the answers to an API method's calls until window.release(i, failure), which
# answers the i-th one, with an error if failure is given.
HOLD_ANSWERS = """
    const method = arguments[0], held = [], json = Response.prototype.json;
    Response.prototype.json = async function () {
      const data = await json.call(this);
      if (!this.url.endsWith("/api/" + method)) return data;
      return new Promise((resolve) => held.push((failure) =>
        resolve(failure ? {success: false, message: failure} : data)));
    };
    window.held = held;
    window.release = (i, failure) => held[i](failure);
"""


def open_sync_dialog(site):
    site.button("Sync bCourses Students").click()  # not site.click, which waits for the spinner to go
    return site.find('//*[@role="dialog"]')


def close_dialog(site, dialog):
    dialog.find_element(By.CSS_SELECTOR, ".modal-header .btn-close").click()
    site.wait(lambda: not site.driver.find_elements(By.XPATH, '//*[@role="dialog"]'))


def test_a_sync_that_finishes_after_leaving_the_page_still_says_so(site, database):
    # Has the student's new email on another bCourses account, so it can't be updated.
    with database() as session:
        session.add(User(email="jx@berkeley.edu", name="Someone Else", canvas_id="999"))
        session.commit()
    site.visit(f"{OFFERING}/", TEACHER)
    site.click("Admin")
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.driver.execute_script(HOLD_ANSWERS, "sync_bcourses")
    dialog = open_sync_dialog(site)
    site.wait(lambda: "This will add" in dialog.text)
    site.click("Sync", dialog)
    site.wait(lambda: site.driver.execute_script("return window.held.length") == 1)
    site.driver.execute_script("history.back()")
    site.wait(lambda: not site.has_text("Admin Settings"))
    site.driver.execute_script("window.release(0)")
    site.wait(lambda: site.has_text("Added 2 and removed 0 students, and updated 0 emails. 1 emails weren’t updated."))

    # The details are still there on coming back.
    site.click("Admin")
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    dialog = open_sync_dialog(site)
    site.find('.//summary[.="Your last sync"]', dialog).click()
    site.wait(lambda: "Contact the Sections maintainers" in dialog.text)


def test_the_sync_dialog_knows_a_sync_is_running_after_leaving_and_coming_back(site):
    site.visit(f"{OFFERING}/", TEACHER)
    site.click("Admin")
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.driver.execute_script(HOLD_ANSWERS, "sync_bcourses")
    dialog = open_sync_dialog(site)
    site.wait(lambda: "This will add" in dialog.text)
    site.click("Sync", dialog)
    site.wait(lambda: site.driver.execute_script("return window.held.length") == 1)
    site.driver.execute_script("history.back()")
    # Leaving the page closes the dialog.
    site.wait(lambda: not site.driver.find_elements(By.XPATH, '//*[@role="dialog"]'))

    site.click("Admin")
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    dialog = open_sync_dialog(site)
    assert not site.button("Syncing…", dialog).is_enabled()
    site.driver.execute_script("window.release(0)")
    site.wait(lambda: "Added 2 and removed 0 students, and updated 1 emails." in dialog.text)


def test_a_sync_goes_on_while_its_dialog_is_closed(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.driver.execute_script(HOLD_ANSWERS, "sync_bcourses")
    held = "return window.held.length"
    dialog = open_sync_dialog(site)
    site.wait(lambda: "This will add 2" in dialog.text)
    site.click("Sync", dialog)
    site.wait(lambda: site.driver.execute_script(held) == 1)
    close_dialog(site, dialog)

    # Reopened before it's done, the dialog is as it was.
    dialog = open_sync_dialog(site)
    assert not site.button("Syncing…", dialog).is_enabled()
    close_dialog(site, dialog)

    # Closed, the page says it's done, and the dialog has the details.
    site.driver.execute_script("window.release(0)")
    site.wait(lambda: site.driver.find_elements(By.CSS_SELECTOR, ".page-messages .alert-success"))
    assert site.has_text("For the details, open “Sync bCourses Students” on the Admin page.")
    dialog = open_sync_dialog(site)
    site.wait(lambda: "Your last sync" in dialog.text)


def test_a_sync_check_that_fails_after_closing_is_forgotten(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.driver.execute_script(HOLD_ANSWERS, "preview_bcourses_sync")
    held = "return window.held.length"
    dialog = open_sync_dialog(site)
    site.wait(lambda: site.driver.execute_script(held) == 1)
    close_dialog(site, dialog)
    site.driver.execute_script("window.release(0, 'The earlier check failed.')")

    dialog = open_sync_dialog(site)
    site.wait(lambda: site.driver.execute_script(held) == 2)
    site.driver.execute_script("window.release(1)")
    site.wait(lambda: "This will add 2" in dialog.text)
    assert not site.has_text("The earlier check failed.")


def test_reopening_the_sync_dialog_during_a_check_checks_again(site, database):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.driver.execute_script(HOLD_ANSWERS, "preview_bcourses_sync")
    held = "return window.held.length"
    dialog = open_sync_dialog(site)
    site.wait(lambda: site.driver.execute_script(held) == 1)
    close_dialog(site, dialog)
    # Changes what a sync would do, after the server answered the first check.
    with database() as session:
        dropped = User(email="dropped@example.com", name="Dropped")
        dropped.set_role(str(COURSE), is_staff=False)
        session.add(dropped)
        session.commit()

    dialog = open_sync_dialog(site)
    site.driver.execute_script("window.release(0)")
    site.wait(lambda: site.driver.execute_script(held) == 2)
    assert "Checking bCourses" in dialog.text
    site.driver.execute_script("window.release(1)")
    site.wait(lambda: "This will add 2 and remove 1 students" in dialog.text)


def test_a_failed_sync_shows_why_next_to_the_button(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    size = site.driver.get_window_size()
    try:
        site.driver.set_window_size(1280, 600)
        site.click("Roster Management", site.find('//*[@role="tablist"]'))
        site.driver.execute_script(HOLD_ANSWERS, "sync_bcourses")
        dialog = open_sync_dialog(site)
        site.wait(lambda: "This will add" in dialog.text)
        # As tall as with a long list of students open.
        site.driver.execute_script(
            "arguments[0].querySelector('.modal-body').style.minHeight = '3000px'", dialog)
        button = site.button("Sync", dialog)
        site.driver.execute_script("arguments[0].scrollIntoView({block: 'end', behavior: 'instant'})", button)
        button.click()
        site.wait(lambda: site.driver.execute_script("return window.held.length") == 1)
        site.driver.execute_script("window.release(0, 'bCourses is down.')")
        alert = site.find('.//*[@role="alert"][contains(., "bCourses is down.")]', dialog)
        assert site.driver.execute_script("""
            const box = arguments[0].getBoundingClientRect();
            return box.top >= 0 && box.bottom <= window.innerHeight;
        """, alert)
        # The sync went through on the server, though its answer said otherwise, so the
        # dialog checks again, and still says what went wrong.
        site.wait(lambda: "This course's students already match bCourses." in dialog.text)
        assert "bCourses is down." in dialog.text
    finally:
        site.driver.set_window_size(size["width"], size["height"])


# Makes the messages' clock 20 times as fast: 30 seconds take 1.5.
FAST_TIMERS = """
    const setInterval = window.setInterval;
    window.setInterval = (f, ms, ...args) => setInterval(f, ms === 500 ? ms / 20 : ms, ...args);
"""
NONE_TO_DROP = "No students need to be dropped from tutoring."
BAD_URL = "The staff page URL must be a web address"


def messages(site):
    """The page's messages, from the top."""
    return [alert.text for alert in site.driver.find_elements(By.CSS_SELECTOR, ".page-messages .alert")]


def send_error(site):
    site.click("General", site.find('//*[@role="tablist"]'))
    field = site.find('//input[@id="staff-url"]')
    field.clear()
    field.send_keys("not a link")
    site.click("Save", field.find_element(By.XPATH, ".."))


def send_info(site):
    site.click("Roster Management", site.find('//*[@role="tablist"]'))
    site.click("Copy Students To Drop (Tutoring)")


def test_messages_go_away_after_a_while_but_errors_stay(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.driver.execute_script(FAST_TIMERS)
    send_error(site)
    site.wait(lambda: len(messages(site)) == 1)
    send_info(site)
    site.wait(lambda: len(messages(site)) == 2)
    stays = lambda: time.sleep(2.5) or len(messages(site)) == 2  # noqa: E731
    info, error = [site.find(f'//*[@role="alert"][contains(., "{text}")]') for text in (NONE_TO_DROP, BAD_URL)]
    mouse = ActionChains(site.driver)
    # Not while the mouse is on any message, which would move if one above it went away.
    mouse.move_to_element(error).perform()
    assert stays()
    # Nor while focus is in one.
    site.driver.execute_script("arguments[0].focus()", info.find_element(By.CSS_SELECTOR, ".btn-close"))
    mouse.move_to_element(site.button("Export Students")).perform()
    assert stays()
    # Nor while they're behind a dialog.
    site.driver.execute_script("arguments[0].click()", site.button("Merge Students"))
    dialog = site.find('//*[@role="dialog"]')
    assert stays()
    # Nor while the browser is on another tab.
    site.driver.execute_script("Object.defineProperty(document, 'hidden', {value: true, configurable: true})")
    close_dialog(site, dialog)
    site.driver.execute_script("document.activeElement.blur()")
    assert stays()

    site.driver.execute_script("delete document.hidden")
    site.wait(lambda: len(messages(site)) == 1)
    time.sleep(2.5)
    assert BAD_URL in messages(site)[0]


def test_clear_all_is_never_where_a_messages_x_was(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    send_info(site)
    x = site.find('//*[@role="alert"]//button').rect
    send_error(site)
    clear_all = site.button("Clear all").rect
    # Not in line with the Xs, since closing a message moves it up.
    assert clear_all["x"] + clear_all["width"] < x["x"]
    assert clear_all["y"] >= max(alert.rect["y"] + alert.rect["height"] for alert in
                                 site.driver.find_elements(By.CSS_SELECTOR, ".page-messages .alert"))


def test_closing_a_message_with_the_mouse_doesnt_stop_the_clock(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    site.driver.execute_script(FAST_TIMERS)
    send_info(site)
    site.wait(lambda: len(messages(site)) == 1)
    mouse = ActionChains(site.driver)
    mouse.move_to_element(site.find('//*[@role="alert"]')).perform()
    site.driver.execute_script("arguments[0].click()", site.button("General"))
    field = site.find('//input[@id="staff-url"]')
    field.send_keys("not a link")
    site.driver.execute_script("arguments[0].click()", site.button("Save", field.find_element(By.XPATH, "..")))
    site.wait(lambda: len(messages(site)) == 2)
    # The error, on top, was the one under the mouse; what's left moves up under it.
    site.find('(//*[@role="alert"])[1]//button').click()
    site.wait(lambda: len(messages(site)) == 1)
    mouse.move_to_element(site.find('//input[@id="staff-url"]')).perform()
    site.wait(lambda: messages(site) == [])


def test_repeated_messages_show_once_with_a_count(site):
    site.visit(f"{OFFERING}/admin", TEACHER)
    send_info(site)
    site.wait(lambda: messages(site) == [NONE_TO_DROP])
    send_error(site)
    site.wait(lambda: len(messages(site)) == 2)
    send_info(site)
    # Back on top, since it's the latest.
    site.wait(lambda: messages(site)[0] == f"{NONE_TO_DROP} ×2")
    assert len(messages(site)) == 2

    site.click("Clear all")
    site.wait(lambda: messages(site) == [])


def test_messages_other_than_errors_clear_on_another_page(site, database):
    with database() as session:
        session.get(Section, LAB_ID).students = []
        session.commit()
    site.visit(f"{OFFERING}/admin", TEACHER)
    # 5 times as fast: a message is new for 1 second, and goes away after 6.
    site.driver.execute_script(FAST_TIMERS.replace("ms / 20", "ms / 5"))
    header = site.driver.find_element(By.CSS_SELECTOR, ".navbar-sections")
    send_error(site)
    site.wait(lambda: len(messages(site)) == 1)
    # One that hasn't been in view yet stays, however long ago it was sent.
    site.driver.execute_script("Object.defineProperty(document, 'hidden', {value: true, configurable: true})")
    send_info(site)
    site.wait(lambda: len(messages(site)) == 2)
    time.sleep(1.5)
    site.click("Lab", header)
    site.wait(lambda: site.driver.current_url.endswith("/lab"))
    assert len(messages(site)) == 2

    site.driver.execute_script("delete document.hidden")
    time.sleep(1.5)
    assert len(messages(site)) == 2
    site.click("Discussion", header)
    site.wait(lambda: len(messages(site)) == 1, timeout=2)
    assert BAD_URL in messages(site)[0]

    # A section that couldn't be deleted redirects home, where the error says why.
    site.visit(f"{OFFERING}/section/{LAB_ID}", TEACHER)
    site.click("Roster", site.find('//*[@role="tablist"]'))
    site.driver.execute_script(HOLD_ANSWERS, "delete_section")
    site.click("Delete Section")
    site.wait(lambda: site.driver.execute_script("return window.held.length") == 1)
    site.driver.execute_script("window.release(0, 'It has students.')")
    site.wait(lambda: site.driver.current_url.rstrip("/") == f"{site.base_url}{OFFERING}")
    site.wait(lambda: messages(site) == ["It has students."])
