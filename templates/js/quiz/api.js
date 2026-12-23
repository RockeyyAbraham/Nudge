const base = "/api/quiz";
export const $ = id => document.getElementById(id);
export const esc = value => String(value).replaceAll("&","&amp;").replaceAll("<","&lt;")
    .replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#39;");
export const text = value => typeof value === "string" && value.trim().length > 0;
export const id = value => text(value) && /^[a-zA-Z0-9_-]+$/.test(value);
export const modes = {practice:"Practice", mock:"Mock exam"};
export const levels = {mixed:"Mixed difficulty", easy:"Easy", medium:"Medium", hard:"Hard"};
export const time = seconds => Math.floor(seconds/60) + "m " + (seconds%60) + "s";

export function requireData(ok) {
    if (!ok) throw new Error("The Quiz service returned incomplete or incompatible data. Please try again.");
}
export async function request(path, options={}) {
    let response;
    try {
        response = await NudgeSession.fetch(path,{cache:"no-store", ...options});
    } catch (error) {
        if (error.name==="AbortError") throw error;
        throw new Error("Couldn’t connect to Nudge. Check your connection and try again.");
    }
    if (response.status === 401) throw Object.assign(new Error("Sign in to access your quizzes."),{status:401});
    const json = await response.json().catch(()=>null);
    if (!response.ok) throw Object.assign(new Error(json?.message || "Couldn’t reach the Quiz service."), {status:response.status});
    requireData(json && typeof json === "object");
    return json;
}
export const read = path => request(base+path);
export const send = (path, data, method="POST", key=crypto.randomUUID()) => request(base+path,{
    method, headers:{"Content-Type":"application/json","Idempotency-Key":key}, body:JSON.stringify(data)
});

export function capabilities(value) {
    requireData(value.version===1 && Array.isArray(value.configurations) && Array.isArray(value.features));
    return {
        configurations:value.configurations.filter(c => c && Object.hasOwn(modes,c.mode) &&
            Object.hasOwn(levels,c.difficulty) && [5,10,20,30].includes(c.count) &&
            id(c.subject_id)),
        features:new Set(value.features.filter(f=>f!=="resume" || value.features.includes("history")))
    };
}

export function question(q) {
    requireData(q && id(q.id) && id(q.topic_id) && text(q.topic) && Number.isInteger(q.module) &&
        q.module>0 && text(q.prompt) && Array.isArray(q.options) && q.options.length>=2 &&
        q.options.every(o=>o && id(o.id) && text(o.text) && Object.keys(o).every(k=>k==="id" || k==="text")) &&
        new Set(q.options.map(o=>o.id)).size===q.options.length &&
        new Set(q.options.map(o=>o.text.trim())).size===q.options.length &&
        typeof q.saved==="boolean");
    requireData(!["correct_id","correct_answer","explanation","hint","answer_key","is_correct"].some(k=>k in q));
    if (q.blocks !== undefined) {
        requireData(Array.isArray(q.blocks));
        for (const block of q.blocks) {
            requireData(block && (
                (block.type==="code" && text(block.text)) ||
                (block.type==="math" && text(block.mathml)) ||
                (block.type==="diagram" && id(block.media_id) && text(block.alt)) ||
                (block.type==="table" && Array.isArray(block.rows) && block.rows.length &&
                    block.rows.every(row=>Array.isArray(row) && row.length && row.length===block.rows[0].length && row.every(v=>typeof v==="string")))
            ));
        }
    }
    return q;
}

export function attempt(a, spec, previous) {
    requireData(a && id(a.id) && id(a.subject_id) && text(a.subject) && Object.hasOwn(modes,a.mode) &&
        Object.hasOwn(levels,a.difficulty) && ["active","submitted"].includes(a.status) &&
        Number.isInteger(a.version) && Number.isInteger(a.elapsed_seconds) && a.elapsed_seconds>=0 &&
        Array.isArray(a.questions) && a.questions.length>0 && a.questions.length<=30 &&
        new Set(a.questions.map(q=>q?.id)).size===a.questions.length);
    if (spec) requireData(a.status==="active" && a.mode===spec.mode && a.subject_id===spec.subject_id &&
        a.difficulty===spec.difficulty && a.questions.length===spec.count);
    if (previous) requireData(a.id===previous.id && a.version>previous.version && a.mode===previous.mode &&
        a.subject_id===previous.subject_id && a.questions.length===previous.questions.length);
    const done = a.status==="submitted";
    for (const [i,q] of a.questions.entries()) {
        question(q);
        const has = v=>q.options.some(o=>o.id===v);
        requireData(typeof q.flagged==="boolean" && (q.answer_id===null || has(q.answer_id)));
        if (spec) requireData(spec.topic_ids.includes(q.topic_id));
        if (previous) {
            const old=previous.questions[i];
            requireData(old.id===q.id && old.topic_id===q.topic_id &&
                (!old.feedback || (q.feedback && old.answer_id===q.answer_id)));
        }
        if (!done) requireData(!q.feedback || (a.mode==="practice" && q.answer_id!==null));
        if (done || q.feedback) requireData(q.feedback && has(q.feedback.correct_id) && text(q.feedback.explanation));
    }
    if (done) {
        const r=a.result;
        requireData(r && Number.isFinite(r.score_percent) && r.score_percent>=0 && r.score_percent<=100 &&
            [r.correct,r.incorrect,r.unanswered].every(n=>Number.isInteger(n) && n>=0) &&
            r.correct+r.incorrect+r.unanswered===a.questions.length && Array.isArray(r.topics) &&
            r.topics.every(t=>t && a.questions.some(q=>q.topic_id===t.topic_id) &&
                Number.isInteger(t.total) && Number.isInteger(t.correct) && t.correct>=0 && t.correct<=t.total &&
                t.total===a.questions.filter(q=>q.topic_id===t.topic_id).length) &&
            new Set(r.topics.map(t=>t.topic_id)).size===r.topics.length &&
            r.topics.length===new Set(a.questions.map(q=>q.topic_id)).size);
    }
    return a;
}
