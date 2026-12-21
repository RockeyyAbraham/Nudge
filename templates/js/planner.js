"use strict";

const $ = (id) => document.getElementById(id);
const calendar = $("calendar-grid");
const scroll = $("calendar-scroll");
const editor = $("session-dialog");
const form = $("session-form");
const settingsDialog = $("settings-dialog");
const settings = $("settings-form");
const examsForm = $("exams-form");
const examSubject = examsForm.elements.subject;
const examDate = examsForm.elements.exam_date;
const examModules = examsForm.elements.module_count;
const agent = $("agent-form");
const mobile = matchMedia("(max-width: 700px)");
const colors = ["#83b5f0", "#b1a0df", "#83c6ac", "#d0a079", "#c28fac", "#79bbca", "#bdbc7c"];
const shortDate = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const fullDate = new Intl.DateTimeFormat(undefined, { weekday: "long", month: "long", day: "numeric" });
const monthDate = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric" });
const weekday = new Intl.DateTimeFormat(undefined, { weekday: "short" });
const subjectShortNames = new Map([
    ["machine learning", "ML"],
    ["artificial intelligence", "AI"],
    ["database management system", "DBMS"],
    ["database management systems", "DBMS"],
    ["database systems", "DBMS"],
    ["operating systems", "OS"],
]);
let selected = new Date();
let view = mobile.matches ? "day" : "week";
let plan;
let settingsMode = "subjects";
let focusedExam;
let syllabusRequest = 0;
let syllabusState;
let syllabusModules = [];
let syllabusCheckedCode;
let busy = false;
let editing;
let proposal;
let preview = true;
let panel = !mobile.matches;
let drag;
let suppressClick = 0;
let history = [];
let historyKey;

function el(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
}

function key(day) {
    return [day.getFullYear(), day.getMonth() + 1, day.getDate()]
        .map((part) => String(part).padStart(2, "0")).join("-");
}

function parse(date) {
    const [year, month, day] = date.split("-").map(Number);
    return new Date(year, month - 1, day, 12);
}

function shift(day, count) {
    const next = new Date(day);
    next.setDate(day.getDate() + count);
    return next;
}

function week(day) {
    const monday = shift(day, -(day.getDay() + 6) % 7);
    return Array.from({ length: 7 }, (_, index) => shift(monday, index));
}

function minute() {
    const now = new Date();
    return now.getHours() * 60 + now.getMinutes();
}

function clock(value) {
    return [Math.floor(value / 60), value % 60].map((part) => String(part).padStart(2, "0")).join(":");
}

function time(value) {
    const [hour, minutes] = value.split(":").map(Number);
    return hour * 60 + minutes;
}

function duration(value) {
    const hours = Math.floor(value / 60);
    const rest = value % 60;
    return hours ? `${hours}h${rest ? ` ${rest}m` : ""}` : `${rest}m`;
}

function total(tasks) {
    return tasks.reduce((sum, task) => sum + (task.kind === "Unavailable" ? 0 : task.minutes), 0);
}

function position(item, start, minutes) {
    item.style.top = `${start / 14.4}%`;
    if (minutes !== undefined) item.style.height = `${minutes / 14.4}%`;
}

function color(item, id) {
    const index = plan?.settings.subjects.findIndex((subject) => subject.id === id) ?? -1;
    item.style.setProperty("--subject", colors[Math.max(0, index) % colors.length]);
}

function occurs(task, day) {
    return task.date === day || (task.weekly && day > task.date &&
        parse(day).getDay() === parse(task.date).getDay());
}

function differs(old, next) {
    return !old || !next || ["date", "start", "minutes", "topic", "kind", "subject_id"]
        .some((name) => old[name] !== next[name]);
}

function placement(task) {
    return `${shortDate.format(parse(task.date))}, ${clock(task.start)}–${clock(task.start + task.minutes)}`;
}

function visible(tasks, day) {
    const filter = $("subject-filter").value;
    return tasks.filter((task) => occurs(task, day) &&
        (!filter || task.kind === "Unavailable" || task.subject_id === filter));
}

function subjectLabel(subject) {
    const name = subject.name.trim();
    return subjectShortNames.get(name.toLowerCase()) || name;
}

function session(task, day, changed, removed) {
    const today = key(new Date());
    const missed = !task.completed && task.kind !== "Unavailable" &&
        (day < today || (day === today && task.start + task.minutes <= minute()));
    const state = task.kind === "Unavailable" ? (task.weekly ? "Weekly" : "")
        : task.completed ? "Completed" : missed ? "Missed" : "Upcoming";
    const item = el("button", undefined, "session");
    item.type = "button";
    Object.assign(item.dataset, { task: task.id, kind: task.kind, occurrence: day });
    item.toggleAttribute("data-short", task.minutes < 27);
    item.toggleAttribute("data-completed", task.completed);
    item.toggleAttribute("data-missed", missed);
    item.toggleAttribute("data-preview", changed);
    item.toggleAttribute("data-removed", Boolean(removed));
    item.setAttribute("aria-pressed", String(editing?.id === task.id));
    const subject = plan?.settings.subjects.find((item) => item.id === task.subject_id);
    const label = subject ? subjectLabel(subject) : task.code;
    const name = [label, task.topic].filter(Boolean).join(" · ");
    item.title = [subject?.name || label, task.topic, placement({ ...task, date: day }), task.kind, state,
        removed ? "Current placement" : ""].filter(Boolean).join(" · ");
    item.setAttribute("aria-label", item.title);
    position(item, task.start, task.minutes);
    if (task.kind !== "Unavailable") color(item, task.subject_id);
    if (task.kind === "Revision") {
        const badge = el("span", "R", "revision-badge");
        badge.setAttribute("aria-hidden", "true");
        item.append(badge);
    }
    if (task.minutes >= 27 && label) item.append(el("span", label, "session-subject"));
    item.append(el("strong", task.minutes < 27 ? name : task.topic));
    if (task.minutes >= 27) item.append(el("span", `${clock(task.start)}–${clock(task.start + task.minutes)}`, "session-caption"));
    if (task.minutes >= 45) item.append(el("span", [task.kind, state].filter(Boolean).join(" · "), "session-caption"));
    if (!changed && !task.completed) item.append(el("span", undefined, "resize-grip"));
    return item;
}

function nowLine() {
    calendar.querySelectorAll(".now-line").forEach((item) => item.remove());
    const lane = calendar.querySelector('.time-lane[data-day="' + key(new Date()) + '"]');
    if (!lane) return;
    const line = el("div", undefined, "now-line");
    line.setAttribute("aria-hidden", "true");
    position(line, minute());
    lane.append(line);
    const tick = line.cloneNode();
    tick.append(el("span", clock(minute()), "now-label"));
    calendar.querySelector(".time-axis").append(tick);
}

function dateHeader(day, tasks, month = false) {
    const date = key(day);
    const heading = el("button", undefined, month ? "month-day" : "day-heading");
    heading.type = "button";
    heading.dataset.dayLink = date;
    if (date === key(new Date())) heading.setAttribute("aria-current", "date");
    const study = visible(tasks, date).filter((task) => task.kind !== "Unavailable");
    const count = study.length;
    const completed = study.filter((task) => task.completed).length;
    const minutes = duration(total(study));
    const summary = count
        ? `${count} study ${count === 1 ? "session" : "sessions"}, ${minutes}, ${completed} completed`
        : "no study sessions";
    heading.setAttribute("aria-label", `${fullDate.format(day)}, ${summary}`);
    if (!month) heading.append(el("small", weekday.format(day)));
    heading.append(el("strong", day.getDate()));
    if (count) {
        const badge = el("span", undefined, "study-summary");
        badge.toggleAttribute("data-complete", completed === count);
        badge.append(el("span", `${completed === count ? "✓ " : ""}${count} ${count === 1 ? "session" : "sessions"}`),
            el("span", minutes, "study-duration"));
        heading.append(badge);
    }
    return heading;
}

function calendarDay(day, tasks, month = false) {
    const date = key(day);
    const cell = el("div", undefined, month ? "month-cell" : "day-cell");
    if (month) cell.toggleAttribute("data-outside", day.getMonth() !== selected.getMonth());
    cell.append(dateHeader(day, tasks, month));
    const filter = $("subject-filter").value;
    const calendarSettings = preview && proposal ? proposal.settings : plan?.settings;
    const exams = (calendarSettings?.subjects || []).filter((subject) =>
        subject.exam_date === date && (!filter || subject.id === filter));
    if (exams.length) {
        const cards = el("div", undefined, "exam-cards");
        for (const exam of exams) {
            const card = el("button", undefined, "exam-card");
            card.type = "button";
            card.dataset.examSubject = exam.id;
            card.setAttribute("aria-label", `Edit ${exam.name} exam on ${fullDate.format(day)}`);
            card.title = `${exam.name} exam`;
            const meta = el("span", undefined, "exam-card-meta");
            meta.append(el("span", "Exam", "exam-type"));
            card.append(meta, el("strong", exam.name));
            cards.append(card);
        }
        cell.append(cards);
    }
    return cell;
}

function timeGrid(days, current, tasks, show) {
    const head = el("div", undefined, "time-header");
    const body = el("div", undefined, "time-body");
    const axis = el("div", undefined, "time-axis");
    const old = new Map(current.map((task) => [task.id, task]));
    const next = new Map(tasks.map((task) => [task.id, task]));
    head.append(el("div", "Time", "header-corner"));
    for (let hour = 0; hour < 24; hour += 1) {
        const tick = el("span", clock(hour * 60), "hour-label");
        position(tick, hour * 60);
        axis.append(tick);
    }
    body.append(axis);
    for (const day of days) {
        const date = key(day);
        const cell = calendarDay(day, tasks);
        cell.firstElementChild.toggleAttribute("data-proposed-day", show && proposal.focus_date === date);
        head.append(cell);
        const lane = el("div", undefined, "time-lane");
        lane.dataset.day = date;
        lane.toggleAttribute("data-today", date === key(new Date()));
        const constraints = show ? proposal.constraints : plan?.constraints;
        const free = constraints?.daily_limits?.[date] === 0 ||
            constraints?.free_weekdays?.includes((day.getDay() + 6) % 7);
        lane.classList.toggle("day-unavailable", Boolean(free));
        if (show) {
            for (const task of visible(current, date)) {
                const changed = next.get(task.id);
                if (!changed || changed.date !== task.date || changed.start !== task.start) {
                    lane.append(session(task, date, true, true));
                }
            }
        }
        for (const task of visible(tasks, date)) lane.append(session(task, date, show && differs(old.get(task.id), task)));
        body.append(lane);
    }
    calendar.replaceChildren(head, body);
    nowLine();
}

function renderCalendar() {
    const filter = $("subject-filter");
    const active = filter.value;
    const subjects = plan?.settings.subjects || [];
    filter.replaceChildren(new Option("All subjects", ""), ...subjects.map((subject) => new Option(subjectLabel(subject), subject.id)));
    if (subjects.some((subject) => subject.id === active)) filter.value = active;
    const days = week(selected);
    $("calendar-range").textContent = view === "month" ? monthDate.format(selected) : view === "day"
        ? fullDate.format(selected) : `${shortDate.format(days[0])} – ${shortDate.format(days[6])}, ${days[6].getFullYear()}`;
    $("previous-period").setAttribute("aria-label", `Previous ${view}`);
    $("next-period").setAttribute("aria-label", `Next ${view}`);
    $("calendar-views").querySelectorAll("button").forEach((button) =>
        button.setAttribute("aria-pressed", String(button.dataset.view === view)));
    calendar.dataset.view = view;
    const current = plan?.tasks || [];
    const show = Boolean(proposal && preview);
    const tasks = show ? proposal.tasks : current;
    const weekDates = new Set(days.map(key));
    $("weekly-label").textContent = `Study · Week of ${shortDate.format(days[0])}`;
    $("weekly-minutes").textContent = plan ? duration(total(tasks.filter((task) => weekDates.has(task.date)))) : "—";
    if (view === "month") {
        const first = new Date(selected.getFullYear(), selected.getMonth(), 1);
        const last = new Date(selected.getFullYear(), selected.getMonth() + 1, 0);
        const start = week(first)[0];
        const count = Math.ceil((last.getDate() + (first.getDay() + 6) % 7) / 7) * 7;
        const grid = el("div", undefined, "month-grid");
        for (const day of week(first)) grid.append(el("div", weekday.format(day), "month-label"));
        for (let index = 0; index < count; index += 1) grid.append(calendarDay(shift(start, index), tasks, true));
        calendar.replaceChildren(grid);
    } else {
        timeGrid(view === "day" ? [selected] : days, current, tasks, show);
    }
    $("subject-legend").replaceChildren(...subjects.map((subject) => {
        const dot = el("span", subjectLabel(subject), "subject-dot");
        dot.title = subject.name;
        color(dot, subject.id);
        return dot;
    }));
}

function focusTime(at) {
    const day = key(selected);
    const task = (preview && proposal ? proposal.tasks : plan?.tasks || [])
        .find((item) => item.date === day && item.kind !== "Unavailable" && !item.completed);
    const time = at ?? plan?.settings.preferred_start ??
        (day === key(new Date()) ? minute() : task?.start ?? minute());
    const height = calendar.querySelector(".time-body")?.offsetHeight || 0;
    scroll.scrollTop = Math.max(0, time / 1440 * height - 85);
}

function notice(message, error = false, target = "planner-status") {
    const item = $(target);
    item.textContent = message;
    item.toggleAttribute("data-error", error);
    if (target === "planner-status") $("planner-notice").hidden = !message && $("planner-signin").hidden;
    else item.hidden = !message;
}

function controls() {
    const disabled = busy || !plan;
    for (const id of ["add-session", "agent-message", "delete-session", "delete-exam",
        "duplicate-session", "accept-proposal", "reject-proposal"]) $(id).disabled = disabled;
    $("replan").disabled = disabled || !plan.settings.subjects.length;
    $("undo").disabled = disabled || !plan.can_undo;
    for (const target of [form, settings, agent]) target.querySelector('button[type="submit"]').disabled = disabled;
    examsForm.querySelector('button[type="submit"]').disabled = disabled || examDate.disabled ||
        Boolean(examDate.value && syllabusState);
    $("agent-suggestions").querySelectorAll("button").forEach((button) => { button.disabled = disabled; });
}

async function request(path = "", method = "GET", data = {}) {
    const token = localStorage.getItem("nudge_session_token");
    if (!token) {
        $("planner-signin").hidden = false;
        $("settings-signin").hidden = false;
        throw new Error("Sign in to create and save your study plan.");
    }
    const options = { method, headers: {} };
    if (method !== "GET") {
        options.headers["Content-Type"] = "application/json";
        options.body = JSON.stringify({ version: plan.version, today: key(new Date()), minute: minute(), ...data });
    }
    const response = await NudgeSession.fetch(`/api/planner${path}`, options);
    if (response.status === 401) {
        $("planner-signin").hidden = false;
        $("settings-signin").hidden = false;
    } else if (response.ok) {
        $("planner-signin").hidden = true;
        $("settings-signin").hidden = true;
    }
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
        const error = new Error(body.message || "Could not reach your study plan. Try again.");
        error.code = response.status;
        throw error;
    }
    return body;
}

async function refreshConflict(error) {
    if (error.code !== 409) return;
    try {
        plan = await request();
        proposal = null;
        render();
    } catch {
        // Keep the last loaded plan if refreshing fails.
    }
}

async function save(path, method, data, message, target = "planner-status") {
    if (busy || !plan) return false;
    busy = true;
    controls();
    notice("", false, target);
    try {
        plan = await request(path, method, data);
        proposal = null;
        render();
        notice(message);
        return true;
    } catch (error) {
        await refreshConflict(error);
        notice(error.message, true, target);
        return false;
    } finally {
        busy = false;
        controls();
    }
}

function renderCoverage() {
    const subjects = plan?.settings.subjects || [];
    const container = $("coverage-list");
    const open = new Set(Array.from(container.querySelectorAll("details[open]"), (item) => item.dataset.subject));
    $("coverage-count").textContent = `${subjects.length} ${subjects.length === 1 ? "subject" : "subjects"}`;
    const rows = subjects.map((subject) => {
        const details = el("details");
        details.dataset.subject = subject.id;
        details.open = open.has(subject.id);
        const summary = el("summary", subject.name);
        const list = el("ul", undefined, "coverage-topics");
        let complete = 0;
        for (const name of subject.topics) {
            const matching = plan.tasks.filter((task) => task.subject_id === subject.id &&
                task.kind === "Study" && task.topic.toLowerCase() === name.toLowerCase());
            const done = total(matching.filter((task) => task.completed));
            const scheduled = total(matching);
            if (done >= 60) complete += 1;
            const li = el("li", name);
            li.append(el("small", done >= 60 ? "Complete" : done ? `${duration(done)} completed`
                : scheduled ? `${duration(scheduled)} scheduled` : "Unscheduled"));
            list.append(li);
        }
        const progress = el("progress");
        progress.max = subject.topics.length;
        progress.value = complete;
        progress.setAttribute("aria-label", `${subject.name} topic completion`);
        summary.append(progress, el("span", `${Math.round(complete / progress.max * 100)}%`));
        details.append(summary, list);
        return details;
    });
    container.replaceChildren(...(rows.length ? rows : [el("p", "Add subjects to see syllabus coverage.")]));
    const unscheduled = plan?.unscheduled || [];
    $("unscheduled").hidden = !unscheduled.length;
    $("unscheduled-heading").textContent = `${unscheduled.length} items need more study time`;
    const namesByCode = new Map(subjects.map((subject) => [subject.code, subjectLabel(subject)]));
    $("unscheduled-list").replaceChildren(...unscheduled.map((item) =>
        el("li", `${namesByCode.get(item.code) || item.code} · ${item.topic} · ${duration(item.minutes)} ${item.kind.toLowerCase()}`)));
}

function context() {
    const today = key(new Date());
    const exam = (plan?.settings.subjects || []).filter((subject) => subject.exam_date && subject.exam_date >= today)
        .sort((a, b) => a.exam_date.localeCompare(b.exam_date))[0];
    $("daily-capacity").textContent = plan ? duration(plan.settings.daily_minutes) : "—";
    $("revision-percent").textContent = plan ? `${plan.settings.revision_percent}%` : "—";
    $("exam-caption").textContent = exam ? `${subjectLabel(exam)} · ${shortDate.format(parse(exam.exam_date))}` : "—";
    const suggestions = ["What should I study today?", "How's my progress?", "I only have one hour tomorrow", "Keep Sunday free",
        exam ? `Prioritize ${exam.name} before my exam` : "I prefer studying after 5 PM"];
    $("agent-suggestions").replaceChildren(...suggestions.map((text) => {
        const button = el("button", text);
        button.type = "button";
        button.addEventListener("click", () => {
            $("agent-message").value = text;
            $("agent-message").focus();
        });
        return button;
    }));
}

function changes() {
    const before = new Map(plan.tasks.map((task) => [task.id, task]));
    const after = new Map(proposal.tasks.map((task) => [task.id, task]));
    return [...new Set([...before.keys(), ...after.keys()])].map((id) => [before.get(id), after.get(id)])
        .filter(([old, next]) => differs(old, next));
}

function showProposal(target) {
    preview = true;
    const [old, next] = changes()[0] || [];
    const task = target || next || old;
    if (target) selected = parse(target.date);
    else if (proposal.focus_date) selected = parse(proposal.focus_date);
    else if (task) selected = parse(task.date);
    if (view === "month") view = mobile.matches ? "day" : "week";
    $("subject-filter").value = "";
    renderCalendar();
    $("preview-proposal").setAttribute("aria-pressed", "true");
    focusTime(task?.date === key(selected) ? task.start : undefined);
}

function renderAgent() {
    $("planning-agent").hidden = !panel;
    $("schedule-layout").classList.toggle("agent-closed", !panel);
    $("toggle-agent").setAttribute("aria-expanded", String(panel));
    context();
    $("agent-proposal").hidden = !proposal;
    if (!proposal) return;
    $("proposal-scope").textContent = proposal.scope;
    $("proposal-summary").textContent = proposal.message;
    $("preview-proposal").setAttribute("aria-pressed", String(preview));
    const removedExams = plan.settings.subjects.filter((subject) => subject.exam_date &&
        !proposal.settings.subjects.some((candidate) => candidate.id === subject.id && candidate.exam_date));
    const examChanges = removedExams.map((subject) =>
        el("li", `Remove ${subject.name} exam · ${shortDate.format(parse(subject.exam_date))}`));
    $("proposal-changes").replaceChildren(...examChanges, ...changes().map(([old, next]) => {
        const info = old && next ? `${placement(old)} → ${placement(next)}`
            : next ? `Added ${placement(next)}` : `Removed ${placement(old)}`;
        const item = el("li");
        const button = el("button", `${(next || old).topic} · ${info}`, "proposal-jump");
        button.type = "button";
        button.addEventListener("click", () => {
            showProposal(next || old);
            if (mobile.matches) toggleAgent(false);
        });
        item.append(button);
        return item;
    }));
}

function render() {
    if (plan?.initial) $("planner-avatar").textContent = plan.initial;
    renderCalendar();
    renderCoverage();
    renderAgent();
    controls();
}

function sessionFields() {
    const fields = form.elements;
    const blocked = fields.kind.value === "Unavailable";
    $("session-subject-label").hidden = blocked;
    $("session-weekly").hidden = !blocked;
    $("session-completed").hidden = blocked;
    fields.subject_id.required = !blocked;
    $("topic-label").textContent = blocked ? "Activity" : "Topic";
    const topics = blocked ? ["Sleep", "Break", "College", "Personal commitment", "Other"]
        : plan.settings.subjects.find((subject) => subject.id === fields.subject_id.value)?.topics || [];
    $("topic-options").replaceChildren(...topics.map((topic) => new Option(topic)));
}

function openSession(task, date, start, duplicate = false) {
    if (!plan || busy) return;
    editing = duplicate ? null : task;
    const fields = form.elements;
    fields.subject_id.replaceChildren(...plan.settings.subjects.map((subject) => new Option(subject.name, subject.id)));
    fields.kind.value = task?.kind || (plan.settings.subjects.length ? "Study" : "Unavailable");
    if (task?.subject_id) {
        fields.subject_id.value = task.subject_id;
        if (!fields.subject_id.value && !duplicate) fields.subject_id.append(new Option(task.code, task.subject_id, true, true));
    }
    fields.topic.value = task?.topic || "";
    fields.date.value = date;
    fields.start.value = clock(start);
    fields.end.value = clock(Math.min(1440, start + (task?.minutes || 60)));
    fields.completed.checked = Boolean(task?.completed && !duplicate);
    fields.weekly.checked = Boolean(task?.weekly);
    $("session-title").textContent = duplicate ? "Duplicate session" : task ? "Edit session" : "Add study session";
    $("delete-session").hidden = !editing;
    $("duplicate-session").hidden = !editing;
    notice("", false, "session-status");
    sessionFields();
    if (!editor.open) editor.showModal();
    if (editing) calendar.querySelectorAll('[data-task="' + editing.id + '"]').forEach((item) =>
        item.setAttribute("aria-pressed", "true"));
    if (duplicate) fields.date.focus();
}

function appendSubject(subject = {}) {
    const group = $("subject-form-template").content.firstElementChild.cloneNode(true);
    group.dataset.subject = subject.id || "";
    for (const name of ["name", "code", "topics"]) {
        group.querySelector('[name="' + name + '"]').value = name === "topics"
            ? (subject.topics || []).join("\n") : subject[name] || "";
    }
    if (subject.module_count) {
        group.querySelector('[name="code"]').readOnly = true;
        group.querySelector('[name="topics"]').readOnly = true;
        group.querySelector(".subject-syllabus-hint").hidden = false;
    }
    $("settings-subjects").append(group);
    return group;
}

function populateSettings() {
    const fields = settings.elements;
    const { daily_minutes, revision_percent, preferred_start, subjects } = plan.settings;
    fields.daily_minutes.value = daily_minutes;
    fields.revision_percent.value = revision_percent;
    fields.preferred_start.value = preferred_start == null ? "" : clock(preferred_start);
    $("settings-subjects").replaceChildren();
    subjects.forEach(appendSubject);
    const weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
    const rules = [];
    for (const [date, limit] of Object.entries(plan.constraints?.daily_limits || {})) {
        if (date >= key(new Date())) rules.push([date, `${shortDate.format(parse(date))} · ${limit ? duration(limit) : "Day off"}`]);
    }
    for (const day of plan.constraints?.free_weekdays || []) rules.push([String(day), `Every ${weekdays[day]} · Day off`]);
    const container = $("active-constraints");
    container.hidden = !rules.length;
    container.replaceChildren(...rules.map(([value, text]) => {
        const item = el("div", text);
        item.dataset.constraint = value;
        const remove = el("button", "Remove");
        remove.type = "button";
        remove.setAttribute("aria-label", `Remove constraint for ${text}`);
        remove.addEventListener("click", () => item.remove());
        item.append(remove);
        return item;
    }));
    notice("", false, "settings-status");
    return subjects.length ? $("add-subject") : appendSubject().querySelector("input");
}

async function populateSemesterCourses(placeholder) {
    const source = $("exam-course-source");
    source.textContent = "Loading courses from your Profile…";
    try {
        const response = await NudgeSession.fetch("/api/auth/me");
        if (!response.ok) throw new Error("Profile unavailable.");
        const { profile } = await response.json();
        if (!placeholder.isConnected) return;
        const semester = profile?.semester;
        const curriculum = typeof profileCurriculum === "undefined" ? null : profileCurriculum[semester];
        if (!curriculum) {
            source.textContent = semester ? "Course list unavailable for your semester." : "Save a semester in Profile to see its courses.";
            return;
        }
        const required = curriculum.required.flatMap(([codes, name, choices]) =>
            choices || codes.split(" / ").map((code) => [code, name]));
        const options = new Map(required.map(([code, name]) => [code, { code, name }]));
        let message = `Semester ${semester} courses from your Profile.`;
        if (curriculum.slots?.length) {
            try {
                const { electives } = await request(`/electives/${semester}`);
                for (const [slot, course] of Object.entries(electives)) {
                    if (!curriculum.slots.includes(slot)) continue;
                    const value = course.code || `elective:${slot}`;
                    if (!options.has(value)) options.set(value, course);
                }
            } catch {
                message = `Semester ${semester} required courses. Confirmed electives couldn’t load.`;
            }
        }
        if (!placeholder.isConnected) return;
        for (const [value, { code, name }] of options) {
            const option = new Option(name || code, value);
            Object.assign(option.dataset, { code, name });
            examSubject.append(option);
        }
        source.textContent = message;
    } catch {
        if (placeholder.isConnected) source.textContent = "Couldn’t load your semester courses from Profile.";
    }
}

function selectedExamCourse() {
    if (focusedExam) return plan.settings.subjects.find((item) => item.id === focusedExam);
    if (!examSubject.value) return null;
    return examSubject.selectedOptions[0].dataset;
}

function examCourseMatch(course, code = course?.code) {
    if (!course) return null;
    return plan.settings.subjects.find((item) => code ? item.code === code :
        item.name.toLowerCase() === course.name.toLowerCase());
}

function examCodeConflict(subject, course) {
    return subject && course.name && subject.name.toLowerCase() !== course.name.toLowerCase()
        && subject.name !== subject.code;
}

function updateSyllabusInfo() {
    if (examModules.disabled) return;
    const count = Number(examModules.value);
    const pages = [...new Set(syllabusModules.slice(0, count).flatMap((module) => module.pages))];
    $("exam-syllabus-info").textContent = pages.length
        ? `Original KTU CSE syllabus · PDF pages ${pages.join(", ")}.`
        : examModules.value === "manual" ? "Uses the topics already saved in Subjects."
            : "Choose how many modules to study, starting with Module 1.";
    examModules.required = Boolean(examDate.value);
}

async function loadExamSyllabus() {
    const current = ++syllabusRequest;
    const code = examsForm.elements.code.value.trim().toUpperCase();
    const info = $("exam-syllabus-info");
    const field = $("exam-modules-field");
    field.hidden = examModules.disabled = true;
    $("retry-syllabus").hidden = true;
    syllabusState = null;
    syllabusCheckedCode = null;
    info.hidden = examDate.disabled || !code;
    if (info.hidden) {
        controls();
        return;
    }
    syllabusState = "loading";
    info.textContent = "Checking the original KTU CSE syllabus…";
    controls();
    try {
        const { modules, title } = await request(`/syllabus/${encodeURIComponent(code)}`);
        if (current !== syllabusRequest) return;
        syllabusCheckedCode = code;
        const course = selectedExamCourse();
        const existing = examCourseMatch(course, code);
        if (!modules.length) {
            info.textContent = "No numbered modules for this course in the uploaded syllabus. Add topics under Subjects to generate sessions.";
            return;
        }
        // Older Planner entries can have a manually assigned course code.
        const sourceName = (name) => name.split(" (")[0].toLowerCase().replaceAll("&", " and ")
            .replace(/[^a-z0-9]+/g, " ").trim();
        const sourceTitle = sourceName(title);
        const enteredName = sourceName(course.name || existing?.name || "");
        const initials = sourceTitle.split(" ").filter((word) => !["and", "for", "of"].includes(word))
            .map((word) => word[0]).join("");
        const isDbms = code === "PCCST402" && enteredName === "dbms";
        if (enteredName && enteredName !== sourceTitle && enteredName !== initials && !isDbms && !existing?.module_count) {
            info.textContent = `The syllabus lists ${title} for ${code}. Check the course name and code in Subjects before using its modules.`;
            return;
        }
        syllabusModules = modules;
        examModules.replaceChildren(new Option("Select modules", ""),
            ...modules.map(({ number }) => new Option(number === 1 ? "1 · Module 1" : `${number} · Modules 1–${number}`, String(number))));
        if (existing?.topics.length && !existing.module_count) examModules.add(new Option("Keep saved topics", "manual"));
        examModules.value = existing?.module_count ? String(existing.module_count) : existing?.topics.length ? "manual" : "";
        field.hidden = examModules.disabled = false;
        updateSyllabusInfo();
    } catch {
        if (current !== syllabusRequest) return;
        syllabusState = "error";
        info.textContent = "Couldn’t check the syllabus. Try again before saving an exam date.";
        $("retry-syllabus").hidden = false;
    } finally {
        if (current === syllabusRequest) {
            if (syllabusState === "loading") syllabusState = null;
            controls();
        }
    }
}

function updateExamFields() {
    const course = selectedExamCourse();
    const subject = examCourseMatch(course);
    const code = subject?.code || course?.code || "";
    const codeField = examsForm.elements.code;
    codeField.value = code;
    codeField.readOnly = !course || Boolean(code);
    codeField.required = Boolean(course);
    const conflict = examCodeConflict(subject, course);
    examDate.disabled = !course || Boolean(conflict);
    examDate.required = !subject?.exam_date;
    examDate.value = conflict ? "" : subject?.exam_date || "";
    $("exam-date-hint").hidden = !subject?.exam_date;
    $("delete-exam").hidden = !subject?.exam_date || Boolean(conflict);
    examsForm.querySelector('button[type="submit"]').textContent = subject?.exam_date ? "Save exam" : "Add exam";
    notice(conflict ? `${subject.code} is already assigned to ${subject.name}. Correct it in Subjects before adding this exam.` : "",
        Boolean(conflict), "exams-status");
    loadExamSyllabus();
}

function populateExams() {
    const editingSubject = focusedExam && plan.settings.subjects.find((subject) => subject.id === focusedExam);
    const editing = Boolean(editingSubject);
    $("exam-subject-choice").hidden = examSubject.disabled = editing;
    $("exam-course-source").hidden = editing;
    $("exam-edit-subject").hidden = !editing;
    $("exam-edit-subject").textContent = editingSubject?.name || "";
    const placeholder = new Option("Select a subject", "");
    examSubject.replaceChildren(placeholder);
    if (!editing) populateSemesterCourses(placeholder);
    examDate.max = key(shift(new Date(), 365));
    updateExamFields();
    return editing ? examDate : examSubject;
}

function populatePlanEditor() {
    $("settings-load").hidden = true;
    settings.hidden = settingsMode !== "subjects";
    examsForm.hidden = settingsMode !== "exams";
    return settingsMode === "exams" ? populateExams() : populateSettings();
}

function openSettings(mode, subjectId) {
    settingsMode = mode;
    focusedExam = subjectId;
    $("settings-title").textContent = mode === "exams" ? "Exams" : "Subjects";
    const firstField = plan ? populatePlanEditor() : null;
    if (!settingsDialog.open) settingsDialog.showModal();
    firstField?.focus();
}

function readSettings() {
    const fields = settings.elements;
    const subjects = Array.from($("settings-subjects").children, (group) => {
        const value = (name) => group.querySelector('[name="' + name + '"]').value.trim();
        const subject = plan.settings.subjects.find((item) => item.id === group.dataset.subject);
        return { id: group.dataset.subject, name: value("name"), code: value("code"),
            exam_date: subject?.exam_date, module_count: subject?.module_count,
            topics: value("topics").split(/\r?\n/).map((topic) => topic.trim()).filter(Boolean) };
    });
    const retained = new Set(Array.from($("active-constraints").children, (item) => item.dataset.constraint));
    return {
        settings: { subjects, daily_minutes: fields.daily_minutes.valueAsNumber,
            revision_percent: fields.revision_percent.valueAsNumber,
            preferred_start: fields.preferred_start.value ? time(fields.preferred_start.value) : null },
        remove_limits: Object.keys(plan.constraints?.daily_limits || {}).filter((date) => !retained.has(date)),
        remove_weekdays: (plan.constraints?.free_weekdays || []).filter((day) => !retained.has(String(day))),
    };
}

function snap(lane, y) {
    return Math.round((y - lane.getBoundingClientRect().top) / lane.offsetHeight * 96) * 15;
}

function candidate(event) {
    const lane = drag.resize ? drag.lane : document.elementFromPoint(event.clientX, event.clientY)?.closest(".time-lane");
    if (!lane) return null;
    const task = drag.task;
    const start = drag.resize ? task.start : Math.max(0, Math.min(1440 - task.minutes,
        snap(lane, event.clientY) - drag.offset));
    const minutes = drag.resize ? Math.min(1440 - start, Math.max(15, snap(lane, event.clientY) - start)) : task.minutes;
    const date = lane.dataset.day;
    const overlaps = plan.tasks.some((other) => other.id !== task.id && occurs(other, date) &&
        start < other.start + other.minutes && other.start < start + minutes);
    return { lane, overlaps, task: { ...task, date, start, minutes } };
}

calendar.addEventListener("pointerdown", (event) => {
    if (!plan || busy || proposal && preview || event.button !== 0) return;
    const button = event.target.closest(".session");
    const task = button && plan.tasks.find((item) => item.id === button.dataset.task);
    if (!task || task.completed || task.weekly && task.date !== button.dataset.occurrence) return;
    const lane = button.closest(".time-lane");
    drag = { task, lane, resize: Boolean(event.target.closest(".resize-grip")),
        x: event.clientX, y: event.clientY, offset: snap(lane, event.clientY) - task.start };
    button.setPointerCapture(event.pointerId);
});
calendar.addEventListener("pointermove", (event) => {
    if (!drag || (!drag.ghost && Math.hypot(drag.x - event.clientX, drag.y - event.clientY) < 5)) return;
    drag.ghost?.remove();
    const next = candidate(event);
    drag.ghost = el("div", undefined, "drag-ghost");
    if (next) {
        const { lane, overlaps, task } = next;
        drag.ghost.textContent = `${clock(task.start)}–${clock(task.start + task.minutes)}`;
        drag.ghost.toggleAttribute("data-conflict", overlaps);
        position(drag.ghost, task.start, task.minutes);
        lane.append(drag.ghost);
    }
    const bounds = scroll.getBoundingClientRect();
    if (event.clientY > bounds.bottom - 38) scroll.scrollTop += 12;
    else if (event.clientY < bounds.top + 75) scroll.scrollTop -= 12;
});
calendar.addEventListener("pointerup", (event) => {
    if (!drag) return;
    const next = drag.ghost ? candidate(event) : null;
    if (drag.ghost) suppressClick = Date.now() + 300;
    drag.ghost?.remove();
    const previous = drag.task;
    drag = null;
    if (!next || !differs(previous, next.task)) return;
    if (next.overlaps) notice("This time overlaps with another session or unavailable block.", true);
    else save(`/tasks/${encodeURIComponent(next.task.id)}`, "PATCH", { task: next.task }, "Session updated.");
});
calendar.addEventListener("pointercancel", () => {
    drag?.ghost?.remove();
    drag = null;
});
calendar.addEventListener("click", (event) => {
    const exam = event.target.closest("[data-exam-subject]");
    if (exam) {
        openSettings("exams", exam.dataset.examSubject);
        return;
    }
    const date = event.target.closest("[data-day-link]");
    if (date && view !== "day") {
        selected = parse(date.dataset.dayLink);
        const tasks = preview && proposal ? proposal.tasks : plan?.tasks || [];
        const firstStudy = visible(tasks, date.dataset.dayLink)
            .filter((task) => task.kind !== "Unavailable")
            .sort((a, b) => Number(a.completed) - Number(b.completed) || a.start - b.start)[0];
        view = "day";
        renderCalendar();
        focusTime(firstStudy?.start);
    }
    const button = event.target.closest(".session");
    if (!button || Date.now() < suppressClick || button.hasAttribute("data-preview")) return;
    const task = plan?.tasks.find((item) => item.id === button.dataset.task);
    if (task) openSession(task, task.date, task.start);
});
calendar.addEventListener("dblclick", (event) => {
    if (event.target.closest(".session") || proposal && preview) return;
    const lane = event.target.closest(".time-lane");
    if (lane) openSession(null, lane.dataset.day, Math.max(0, Math.min(1425, snap(lane, event.clientY))));
});

form.addEventListener("change", (event) => {
    if (["kind", "subject_id"].includes(event.target.name)) sessionFields();
});
form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const fields = form.elements;
    const start = time(fields.start.value);
    const minutes = time(fields.end.value) - start;
    if (minutes <= 0) {
        notice("End time must be later than start time. Split overnight blocks at 24:00.", true, "session-status");
        return;
    }
    const task = { kind: fields.kind.value, subject_id: fields.subject_id.value, topic: fields.topic.value,
        date: fields.date.value, start, minutes, completed: fields.completed.checked, weekly: fields.weekly.checked };
    const path = editing ? `/tasks/${encodeURIComponent(editing.id)}` : "/tasks";
    if (await save(path, editing ? "PATCH" : "POST", { task }, "Session saved.", "session-status")) {
        editor.close();
        selected = parse(task.date);
        renderCalendar();
        focusTime(start);
    }
});
$("delete-session").addEventListener("click", async () => {
    if (editing && await save(`/tasks/${encodeURIComponent(editing.id)}`, "DELETE", {}, "Session deleted.", "session-status")) editor.close();
});
$("duplicate-session").addEventListener("click", () => openSession(editing, editing.date, editing.start, true));
$("close-session").addEventListener("click", () => editor.close());
editor.addEventListener("close", () => {
    editing = null;
    calendar.querySelectorAll('.session[aria-pressed="true"]').forEach((item) =>
        item.setAttribute("aria-pressed", "false"));
});

function navigate(direction) {
    if (view === "month") selected = new Date(selected.getFullYear(), selected.getMonth() + direction, 1);
    else selected = shift(selected, direction * (view === "week" ? 7 : 1));
    renderCalendar();
}

$("calendar-views").addEventListener("click", (event) => {
    const button = event.target.closest("[data-view]");
    if (!button) return;
    const month = view === "month";
    view = button.dataset.view;
    renderCalendar();
    if (month) focusTime();
});
$("subject-filter").addEventListener("change", renderCalendar);
$("previous-period").addEventListener("click", () => navigate(-1));
$("next-period").addEventListener("click", () => navigate(1));
$("go-today").addEventListener("click", () => { selected = new Date(); renderCalendar(); focusTime(minute()); });
$("open-settings").addEventListener("click", () => openSettings("subjects"));
$("open-exams").addEventListener("click", () => openSettings("exams"));
$("exams-add-subject").addEventListener("click", () => openSettings("subjects"));
examSubject.addEventListener("change", updateExamFields);
examsForm.elements.code.addEventListener("change", loadExamSyllabus);
examModules.addEventListener("change", updateSyllabusInfo);
examDate.addEventListener("input", () => {
    updateSyllabusInfo();
    controls();
});
$("retry-syllabus").addEventListener("click", loadExamSyllabus);
$("delete-exam").addEventListener("click", () => deleteExam(examCourseMatch(selectedExamCourse())));
$("close-settings").addEventListener("click", () => settingsDialog.close());
$("retry-settings").addEventListener("click", loadPlan);
$("add-session").addEventListener("click", () => openSession(null, key(selected),
    plan.settings.preferred_start ?? Math.min(1380, Math.floor(minute() / 15) * 15)));
$("undo").addEventListener("click", () => save("/undo", "POST", {}, "Last schedule change undone."));
$("replan").addEventListener("click", () => save("/replan", "POST", {}, "Schedule updated."));
$("add-subject").addEventListener("click", () => {
    if ($("settings-subjects").children.length >= 12) notice("Add up to 12 subjects.", true, "settings-status");
    else appendSubject().querySelector("input").focus();
});
$("settings-subjects").addEventListener("click", (event) => {
    const button = event.target.closest(".remove-subject");
    if (!button) return;
    button.closest("fieldset").remove();
    $("add-subject").focus();
});
settings.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (await save("", "PUT", readSettings(), "Subjects saved. Set or edit exam dates in Exams.", "settings-status")) {
        settingsDialog.close();
        focusTime();
    }
});

async function deleteExam(subject) {
    if (!subject?.exam_date || busy) return;
    if (!window.confirm(`Delete the ${subject.name} exam and its unfinished automatic sessions?`)) return;
    if (await save(`/exams/${encodeURIComponent(subject.id)}`, "DELETE", {}, `${subject.name} exam deleted.`, "exams-status")) {
        settingsDialog.close();
    }
}

examsForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!plan || examDate.disabled || (examDate.value && syllabusState)) return;
    const course = selectedExamCourse();
    const code = examsForm.elements.code.value.trim().toUpperCase();
    if (!code) {
        notice("Enter the registered course code.", true, "exams-status");
        return;
    }
    const date = examDate.value || null;
    if (date && code !== syllabusCheckedCode) {
        loadExamSyllabus();
        return;
    }
    const existing = examCourseMatch(course, code);
    if (examCodeConflict(existing, course)) {
        notice(`${code} is already assigned to ${existing.name}. Correct it in Subjects before adding this exam.`, true, "exams-status");
        return;
    }
    if (!date) {
        if (existing?.exam_date) await deleteExam(existing);
        return;
    }
    const moduleCount = examModules.disabled ? existing?.module_count : Number(examModules.value) || undefined;
    if (existing && (existing.exam_date || null) === date && existing.module_count === moduleCount) {
        settingsDialog.close();
        return;
    }
    const subjects = existing
        ? plan.settings.subjects.map((subject) => subject === existing ? { ...subject, exam_date: date, module_count: moduleCount } : subject)
        : [...plan.settings.subjects, { code, name: course.name || code, exam_date: date, module_count: moduleCount, topics: [] }];
    const message = moduleCount ? "Exam saved and study plan built from the selected syllabus modules."
        : existing?.topics.length ? "Exam saved." : "Exam saved. Add topics in Subjects to generate study sessions.";
    if (await save("", "PUT", { settings: { ...plan.settings, subjects } }, message, "exams-status")) {
        settingsDialog.close();
        selected = parse(date);
        renderCalendar();
        focusTime();
    }
});

function toggleAgent(open) {
    panel = open;
    renderAgent();
    controls();
    $(open && plan ? "agent-message" : "toggle-agent").focus();
}
$("toggle-agent").addEventListener("click", () => toggleAgent(!panel));
$("close-agent").addEventListener("click", () => toggleAgent(false));
mobile.addEventListener("change", (event) => {
    if (!event.matches) return;
    view = "day";
    panel = false;
    render();
    focusTime();
});

function addMessage(role, text, persist = true) {
    const item = el("div", undefined, "agent-message");
    item.dataset.role = role;
    item.append(el("span", role === "user" ? "You" : "Planning Agent", "sr-only"), el("p", text));
    const log = $("agent-history");
    log.append(item);
    log.scrollTop = log.scrollHeight;
    if (persist) {
        history = [...history, { role, content: text }].slice(-30);
        if (historyKey) {
            try { sessionStorage.setItem(historyKey, JSON.stringify(history)); } catch {
                // Storage is optional for the chat.
            }
        }
    }
    return item;
}

$("agent-message").addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    agent.requestSubmit();
});

agent.addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = $("agent-message");
    const text = input.value.trim();
    if (!text || busy || !plan) return;
    const previous = history.slice(-12);
    input.value = "";
    addMessage("user", text);
    const waiting = addMessage("assistant", "Let me check…", false);
    busy = true;
    controls();
    try {
        const result = await request("/proposal", "POST", { message: text, history: previous });
        waiting.remove();
        addMessage("assistant", result.message);
        if (result.preserve_proposal) return;
        proposal = result.proposal;
        preview = true;
        render();
        if (proposal) showProposal();
    } catch (error) {
        waiting.remove();
        addMessage("assistant", error.message);
        input.value = text;
        await refreshConflict(error);
    } finally {
        busy = false;
        controls();
        input.focus();
    }
});
$("preview-proposal").addEventListener("click", () => {
    if (mobile.matches) {
        showProposal();
        toggleAgent(false);
    } else if (!preview) showProposal();
    else {
        preview = false;
        renderCalendar();
        $("preview-proposal").setAttribute("aria-pressed", "false");
    }
});
$("accept-proposal").addEventListener("click", async () => {
    if (proposal && await save("/proposal/accept", "POST", { token: proposal.token }, "Proposed changes saved.")) {
        addMessage("assistant", "Saved the accepted schedule changes.");
        $("agent-message").focus();
    }
});
$("reject-proposal").addEventListener("click", async () => {
    if (!proposal || busy) return;
    busy = true;
    controls();
    try {
        await request("/proposal/reject", "POST", { token: proposal.token });
        proposal = null;
        addMessage("assistant", "Proposal discarded.");
        render();
    } catch (error) {
        addMessage("assistant", error.message);
    } finally {
        busy = false;
        controls();
        $("agent-message").focus();
    }
});

async function loadPlan() {
    $("settings-load-status").textContent = "Loading your study plan…";
    $("retry-settings").hidden = true;
    try {
        plan = await request();
        const claims = localStorage.getItem("nudge_session_token").split(".")[1];
        try {
            const session = JSON.parse(atob(claims.replace(/-/g, "+").replace(/_/g, "/")));
            if (session.sub) {
                historyKey = `nudge_planner_history_${session.sub}`;
                history = JSON.parse(sessionStorage.getItem(historyKey) || "[]");
                for (const message of history) addMessage(message.role, message.content, false);
            }
        } catch {
            // Non-JWT sessions can still use the Planner.
        }
        render();
        focusTime();
        if (settingsDialog.open) populatePlanEditor().focus();
        notice(plan.settings.subjects.length ? "" : "Open Exams to schedule a course from your Profile semester.");
    } catch (error) {
        notice(error.message, true);
        $("settings-load-status").textContent = error.message;
        $("retry-settings").hidden = !$("settings-signin").hidden;
    }
}

const zone = new Intl.DateTimeFormat(undefined, { timeZoneName: "short" }).formatToParts()
    .find((part) => part.type === "timeZoneName");
$("timezone").textContent = zone?.value || "";
render();
focusTime();
setInterval(nowLine, 30000);
loadPlan();
