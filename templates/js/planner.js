"use strict";

const byId = (id) => document.getElementById(id);
const dateFormat = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const monthFormat = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric" });
const shortWeekday = new Intl.DateTimeFormat(undefined, { weekday: "short" });
const narrowWeekday = new Intl.DateTimeFormat(undefined, { weekday: "narrow" });
const fullDay = new Intl.DateTimeFormat(undefined, { weekday: "long", month: "long", day: "numeric" });
const subjectColors = ["#7db6ff", "#ad9df4", "#71c8e8", "#a8cbff", "#a6b8f6", "#7cd2ca"];
const STUDY_MINUTES = 60;
const dialog = byId("settings-dialog");
const settingsForm = byId("settings-form");
const subjectForms = byId("settings-subjects");
const calendar = byId("calendar-grid");
const calendarViews = byId("calendar-views");
let calendarView = "week";
let selectedDate = new Date();
let plan = null;
let busy = false;

function addDays(day, amount) {
    const next = new Date(day);
    next.setDate(next.getDate() + amount);
    return next;
}

function dateKey(day) {
    return [day.getFullYear(), day.getMonth() + 1, day.getDate()]
        .map((part) => String(part).padStart(2, "0")).join("-");
}

function parseDate(value) {
    const [year, month, day] = value.split("-").map(Number);
    return new Date(year, month - 1, day, 12);
}

function mondayFor(day) {
    return addDays(day, -((day.getDay() + 6) % 7));
}

function daysForMonth(day) {
    const first = new Date(day.getFullYear(), day.getMonth(), 1, 12);
    const last = new Date(day.getFullYear(), day.getMonth() + 1, 0, 12);
    const start = mondayFor(first);
    const length = Math.ceil((last.getDate() + (first.getDay() + 6) % 7) / 7) * 7;
    return Array.from({ length }, (_, offset) => addDays(start, offset));
}

function moveCalendar(direction) {
    if (calendarView === "month") {
        const target = new Date(selectedDate.getFullYear(), selectedDate.getMonth() + direction, 1, 12);
        const last = new Date(target.getFullYear(), target.getMonth() + 1, 0, 12);
        target.setDate(Math.min(selectedDate.getDate(), last.getDate()));
        selectedDate = target;
    } else {
        selectedDate = addDays(selectedDate, direction * 7);
    }
    render();
}

function duration(minutes) {
    const hours = Math.floor(minutes / 60);
    const remainder = minutes % 60;
    return hours ? `${hours}h${remainder ? ` ${remainder}m` : ""}` : `${remainder}m`;
}

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function colorSubject(node, id) {
    const index = plan?.settings.subjects.findIndex((subject) => subject.id === id) ?? -1;
    const color = subjectColors[index % subjectColors.length] ?? subjectColors[0];
    node.style.setProperty("--subject-color", color);
}

function progress(id, value, max) {
    const meter = byId(id);
    meter.max = Math.max(max, 1);
    meter.value = Math.min(value, meter.max);
}

function status(message, error = false, target = "planner-status") {
    const node = byId(target);
    node.textContent = message;
    node.hidden = !message;
    node.toggleAttribute("data-error", error);
}

function updateControls() {
    byId("open-settings").disabled = busy || !plan;
    byId("replan").disabled = busy || !plan?.settings.subjects.length;
    settingsForm.querySelector('button[type="submit"]').disabled = busy;
    document.querySelectorAll(".task-toggle").forEach((button) => { button.disabled = busy; });
}

async function callPlanner(path = "", method = "GET", data = {}) {
    const token = localStorage.getItem("nudge_session_token");
    if (!token) {
        byId("planner-signin").hidden = false;
        throw new Error("Sign in to create and save your study plan.");
    }
    const options = { method, headers: { Authorization: `Bearer ${token}` } };
    if (method !== "GET") {
        options.headers["Content-Type"] = "application/json";
        options.body = JSON.stringify({ version: plan.version, today: dateKey(new Date()), ...data });
    }
    const response = await fetch(`/api/planner${path}`, options);
    if (response.status === 401) {
        byId("planner-signin").hidden = false;
        throw new Error("Your session has expired. Sign in to continue.");
    }
    const body = await response.json();
    if (!response.ok) throw new Error(body.message || "Could not load your study plan.");
    return body;
}

function renderStats(tasksByDate, week) {
    if (!plan) return;
    const today = dateKey(new Date());
    const { daily_minutes: daily, revision_percent: revision, subjects } = plan.settings;
    const nextExam = subjects.filter((subject) => subject.exam_date >= today)
        .sort((a, b) => a.exam_date.localeCompare(b.exam_date))[0];
    const weekly = week.flatMap((date) => tasksByDate.get(dateKey(date)) || [])
        .reduce((sum, task) => sum + task.minutes, 0);
    byId("daily-capacity").textContent = duration(daily);
    byId("weekly-minutes").textContent = duration(weekly);
    progress("weekly-progress", weekly, daily * week.length);
    byId("revision-percent").textContent = `${revision}%`;
    byId("exam-countdown").textContent = "—";
    byId("exam-caption").textContent = subjects.length ? "No upcoming exams" : "Add an exam in Settings";
    if (nextExam) {
        const days = Math.round((parseDate(nextExam.exam_date) - parseDate(today)) / 86_400_000);
        byId("exam-countdown").textContent = days ? `${days} ${days === 1 ? "day" : "days"}` : "Today";
        byId("exam-caption").textContent = `${nextExam.code} · ${dateFormat.format(parseDate(nextExam.exam_date))}`;
    }
}

function renderCalendar(days, tasksByDate, examsByDate, today, selectedKey) {
    const monthly = calendarView === "month";
    const headers = monthly ? days.slice(0, 7).map((day) => {
        const label = element("div", undefined, "calendar-column");
        label.setAttribute("aria-hidden", "true");
        label.append(element("span", shortWeekday.format(day)), element("span", narrowWeekday.format(day)));
        return label;
    }) : [];
    const buttons = days.map((day) => {
        const key = dateKey(day);
        const tasks = tasksByDate.get(key) || [];
        const exams = examsByDate.get(key) || [];
        const button = element("button", undefined, "calendar-day");
        button.type = "button";
        button.dataset.date = key;
        const examLabels = exams.map((exam) => `${exam.name} exam`);
        const taskLabel = `${tasks.length} study ${tasks.length === 1 ? "block" : "blocks"}`;
        button.setAttribute("aria-label", [fullDay.format(day), ...examLabels, taskLabel].join(", "));
        button.setAttribute("aria-pressed", String(key === selectedKey));
        button.toggleAttribute("data-exam", exams.length > 0);
        button.toggleAttribute("data-outside-month", monthly && day.getMonth() !== selectedDate.getMonth());
        if (key === today) button.setAttribute("aria-current", "date");
        if (!monthly) button.append(element("span", shortWeekday.format(day), "calendar-weekday"));
        button.append(element("strong", day.getDate(), "calendar-date"));
        const eventLimit = monthly ? 2 : 4;
        for (const exam of exams.slice(0, eventLimit)) {
            const badge = element("span", undefined, "calendar-exam");
            badge.append(element("strong", exam.code), element("span", "Exam"));
            badge.title = `${exam.name} exam`;
            button.append(badge);
        }
        for (const task of tasks.slice(0, Math.max(0, eventLimit - exams.length))) {
            const card = element("span", undefined, "calendar-task");
            colorSubject(card, task.subject_id);
            card.toggleAttribute("data-completed", task.completed);
            card.append(element("strong", task.code), element("span", task.topic));
            if (monthly) {
                card.title = `${task.code} · ${task.topic}`;
            } else {
                card.append(element("small", `${task.completed ? "✓ " : ""}${duration(task.minutes)}`));
            }
            button.append(card);
        }
        const hiddenEvents = exams.length + tasks.length - eventLimit;
        if (hiddenEvents > 0) {
            const more = element("span", undefined, "calendar-more");
            more.append(`+${hiddenEvents}`, element("span", " more"));
            button.append(more);
        }
        return button;
    });
    calendar.dataset.view = calendarView;
    calendar.replaceChildren(...headers, ...buttons);
    const legend = (plan?.settings.subjects || []).map((subject) => {
        const item = element("span", subject.code, "subject-dot");
        colorSubject(item, subject.id);
        return item;
    });
    if (examsByDate.size) legend.push(element("span", "Exam", "subject-dot exam-dot"));
    byId("subject-legend").replaceChildren(...legend);
}

function renderSelectedDay(tasks, exams) {
    const daily = plan?.settings.daily_minutes;
    const scheduled = tasks.reduce((sum, task) => sum + task.minutes, 0);
    byId("selected-date").textContent = fullDay.format(selectedDate);
    const examList = byId("selected-exams");
    examList.hidden = !exams.length;
    examList.replaceChildren(...exams.map((exam) => {
        const row = element("li", undefined, "calendar-exam");
        row.append(element("strong", exam.code), element("span", `${exam.name} exam`));
        return row;
    }));
    byId("selected-minutes").textContent = daily ? `${duration(scheduled)} / ${duration(daily)}` : "";
    progress("daily-progress", scheduled, daily || 1);
    const rows = tasks.map((task) => {
        const row = element("li", undefined, "selected-task");
        row.toggleAttribute("data-completed", task.completed);
        const label = element("div");
        const title = element("strong", task.topic, "subject-dot");
        colorSubject(title, task.subject_id);
        label.append(title, element("small", `${task.code} · ${duration(task.minutes)} · ${task.kind}`));
        const button = element("button", task.completed ? "✓" : "○", "task-toggle");
        button.type = "button";
        button.dataset.task = task.id;
        button.setAttribute("aria-pressed", String(task.completed));
        button.setAttribute("aria-label", `Mark ${task.topic} as ${task.completed ? "incomplete" : "complete"}`);
        row.append(label, button);
        return row;
    });
    byId("selected-tasks").replaceChildren(...(rows.length ? rows : [
        element("li", "No study blocks scheduled.", "planner-empty"),
    ]));
}

function renderCoverage() {
    const subjects = plan?.settings.subjects || [];
    const container = byId("coverage-list");
    byId("coverage-count").textContent = `${subjects.length} ${subjects.length === 1 ? "subject" : "subjects"}`;
    if (!subjects.length) {
        container.replaceChildren(element("p", "Add subjects and topics in Settings to see your coverage.", "planner-empty"));
        return;
    }
    const openSubjects = new Set(Array.from(container.querySelectorAll("details[open]"), (node) => node.dataset.subject));
    const studyByTopic = new Map();
    for (const task of plan.tasks) {
        if (task.kind !== "Study") continue;
        const key = `${task.subject_id}:${task.topic.toLowerCase()}`;
        const topic = studyByTopic.get(key) || { scheduled: 0, completed: 0 };
        if (task.completed) topic.completed += task.minutes;
        else topic.scheduled += task.minutes;
        studyByTopic.set(key, topic);
    }
    const rows = subjects.map((subject) => {
        const details = element("details");
        details.dataset.subject = subject.id;
        details.open = openSubjects.has(subject.id);
        const summary = element("summary");
        const title = element("strong", subject.name, "subject-dot");
        colorSubject(title, subject.id);
        const topics = subject.topics.map((name) => ({
            name, ...studyByTopic.get(`${subject.id}:${name.toLowerCase()}`),
        }));
        const complete = topics.filter((topic) => topic.completed >= STUDY_MINUTES).length;
        const percent = Math.round(complete / topics.length * 100);
        const bar = element("progress");
        bar.max = 100;
        bar.value = percent;
        bar.setAttribute("aria-label", `${subject.name} topic completion`);
        summary.append(title, element("small", `${percent}%`), bar);
        const list = element("ul", undefined, "coverage-topics");
        for (const topic of topics) {
            const item = element("li");
            let label = "Unscheduled";
            if (topic.completed >= STUDY_MINUTES) label = "Complete";
            else if (topic.completed) label = `${duration(topic.completed)} completed`;
            else if (topic.scheduled) label = `${duration(topic.scheduled)} scheduled`;
            item.append(element("span", topic.name), element("small", label));
            list.append(item);
        }
        details.append(summary, list);
        return details;
    });
    container.replaceChildren(...rows);
}

function renderUnscheduled() {
    const unscheduled = plan?.unscheduled || [];
    byId("unscheduled").hidden = !unscheduled.length;
    byId("unscheduled-heading").textContent = `${unscheduled.length} topics need more time`;
    byId("unscheduled-list").replaceChildren(...unscheduled.map((item) =>
        element("li", `${item.code} · ${item.topic} · ${duration(item.minutes)} ${item.kind.toLowerCase()}`)
    ));
}

function render() {
    const today = dateKey(new Date());
    const selectedKey = dateKey(selectedDate);
    const monday = mondayFor(selectedDate);
    const week = Array.from({ length: 7 }, (_, offset) => addDays(monday, offset));
    const monthly = calendarView === "month";
    const rangeLabel = monthly ? monthFormat.format(selectedDate)
        : `${dateFormat.format(monday)} – ${dateFormat.format(week[6])}, ${week[6].getFullYear()}`;
    const range = byId("calendar-range");
    if (range.textContent !== rangeLabel) range.textContent = rangeLabel;
    byId("previous-period").setAttribute("aria-label", `Previous ${calendarView}`);
    byId("next-period").setAttribute("aria-label", `Next ${calendarView}`);
    for (const button of calendarViews.querySelectorAll("[data-view]")) {
        button.setAttribute("aria-pressed", String(button.dataset.view === calendarView));
    }
    const tasksByDate = new Map();
    for (const task of plan?.tasks || []) {
        if (!tasksByDate.has(task.date)) tasksByDate.set(task.date, []);
        tasksByDate.get(task.date).push(task);
    }
    const examsByDate = new Map();
    for (const subject of plan?.settings.subjects || []) {
        if (!examsByDate.has(subject.exam_date)) examsByDate.set(subject.exam_date, []);
        examsByDate.get(subject.exam_date).push(subject);
    }
    if (plan?.initial) byId("planner-avatar").textContent = plan.initial;
    renderStats(tasksByDate, week);
    renderCalendar(monthly ? daysForMonth(selectedDate) : week, tasksByDate, examsByDate, today, selectedKey);
    renderSelectedDay(tasksByDate.get(selectedKey) || [], examsByDate.get(selectedKey) || []);
    renderCoverage();
    renderUnscheduled();
    updateControls();
}

function appendSubject(subject = {}) {
    const group = byId("subject-form-template").content.firstElementChild.cloneNode(true);
    group.dataset.subject = subject.id || "";
    for (const name of ["name", "code", "exam_date", "topics"]) {
        group.querySelector(`[name="${name}"]`).value = name === "topics"
            ? (subject.topics || []).join("\n") : subject[name] || "";
    }
    subjectForms.append(group);
    return group;
}

function openSettings() {
    status("", false, "settings-status");
    settingsForm.elements.daily_minutes.value = plan.settings.daily_minutes;
    settingsForm.elements.revision_percent.value = plan.settings.revision_percent;
    subjectForms.replaceChildren();
    if (plan.settings.subjects.length) plan.settings.subjects.forEach(appendSubject);
    else appendSubject();
    dialog.showModal();
}

function readSettings() {
    const subjects = Array.from(subjectForms.children, (group) => {
        const value = (name) => group.querySelector(`[name="${name}"]`).value.trim();
        return {
            id: group.dataset.subject, name: value("name"), code: value("code"), exam_date: value("exam_date"),
            topics: value("topics").split(/\r?\n/).map((topic) => topic.trim()).filter(Boolean),
        };
    });
    return {
        daily_minutes: settingsForm.elements.daily_minutes.valueAsNumber,
        revision_percent: settingsForm.elements.revision_percent.valueAsNumber,
        subjects,
    };
}

async function changePlan(path, method, data, message, errorTarget = "planner-status") {
    if (busy || !plan) return false;
    busy = true;
    status("", false, errorTarget);
    updateControls();
    try {
        plan = await callPlanner(path, method, data);
        render();
        status(message);
        return true;
    } catch (error) {
        status(error.message, true, errorTarget);
        return false;
    } finally {
        busy = false;
        updateControls();
    }
}

calendar.addEventListener("click", (event) => {
    const button = event.target.closest("[data-date]");
    if (!button) return;
    selectedDate = parseDate(button.dataset.date);
    render();
    calendar.querySelector('[aria-pressed="true"]').focus({ preventScroll: true });
});

calendarViews.addEventListener("click", (event) => {
    const button = event.target.closest("[data-view]");
    if (!button || button.dataset.view === calendarView) return;
    calendarView = button.dataset.view;
    render();
});

byId("previous-period").addEventListener("click", () => moveCalendar(-1));
byId("next-period").addEventListener("click", () => moveCalendar(1));
byId("go-today").addEventListener("click", () => { selectedDate = new Date(); render(); });
byId("open-settings").addEventListener("click", openSettings);
byId("close-settings").addEventListener("click", () => dialog.close());
byId("add-subject").addEventListener("click", () => {
    if (subjectForms.children.length >= 12) {
        status("Add up to 12 subjects.", true, "settings-status");
        return;
    }
    appendSubject().querySelector("input").focus();
});
subjectForms.addEventListener("click", (event) => {
    const button = event.target.closest(".remove-subject");
    if (button) {
        button.closest("fieldset").remove();
        byId("add-subject").focus();
    }
});
settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const saved = await changePlan("", "PUT", { settings: readSettings() }, "Study plan saved.", "settings-status");
    if (saved) dialog.close();
});
byId("replan").addEventListener("click", () => changePlan("/replan", "POST", {}, "Schedule updated."));
byId("selected-tasks").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-task]");
    if (!button) return;
    const id = button.dataset.task;
    const completed = button.getAttribute("aria-pressed") !== "true";
    const saved = await changePlan(`/tasks/${encodeURIComponent(id)}`, "PATCH", { completed },
        completed ? "Study block completed." : "Study block marked incomplete.");
    if (saved) byId("selected-tasks").querySelector(`[data-task="${id}"]`)?.focus({ preventScroll: true });
});

async function loadPlan() {
    render();
    try {
        plan = await callPlanner();
        render();
        if (!plan.settings.subjects.length) status("Add your subjects and exam dates in Settings to build a schedule.");
    } catch (error) {
        status(error.message, true);
    }
}

loadPlan();
