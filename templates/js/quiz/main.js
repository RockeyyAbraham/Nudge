import {$,modes,levels,capabilities,attempt,read,send} from "./api.js";
import {curriculum,topicPicker} from "./topics.js";
import {workspace,library} from "./workspace.js";

const theme=matchMedia("(prefers-color-scheme: light)");
function syncTheme() {
    document.body.dataset.theme=document.documentElement.dataset.theme || (theme.matches?"light":"dark");
}
syncTheme();
theme.addEventListener("change",syncTheme);
new MutationObserver(syncTheme).observe(document.documentElement,{attributes:true,attributeFilter:["data-theme"]});

let caps={features:new Set(),configurations:[]}, subjects, topicIds=[], mode, count, busy=false;
let retryKey, lastPayload;
const feature=name=>caps.features.has(name);
const subject=$("subject");
const loadTopics=topicPicker(ids=>{topicIds=ids;summary();});
const config=()=>caps.configurations.filter(c=>c.subject_id===subject.value);
const payload=()=>({subject_id:subject.value,topic_ids:topicIds,count,mode,difficulty:$("difficulty").value});
function summary() {
    const spec=payload();
    $("summary").innerHTML="<dt>Topics</dt><dd>"+topicIds.length+"</dd>"+(count?
        "<dt>Questions</dt><dd>"+count+"</dd><dt>Mode</dt><dd>"+modes[mode]+"</dd>":"");
    $("coverage").textContent=count && topicIds.length>count ?
        "More topics than questions. Some topics may be left out.":"";
    $("generate").disabled=busy || !topicIds.length || !config().some(c=>
        c.mode===mode && c.count===count && c.difficulty===spec.difficulty);
}
function configure() {
    const options=config();
    $("options").hidden=!options.length;
    $("offline").hidden=!!options.length;
    const available=Object.keys(modes).filter(m=>options.some(c=>c.mode===m));
    if (!available.includes(mode)) mode=available[0];
    $("modes").innerHTML=available.map(m=>'<button class="mode" data-mode="'+m+'" aria-pressed="'+(mode===m)+'"><strong>'+
        modes[m]+'</strong><span>'+(m==="mock"?"Review answers after submission":feature("hints")?"Hints and immediate feedback":"Immediate feedback")+'</span></button>').join("") ||
        '<p>Unavailable for this subject</p>';
    const counts=[5,10,20,30].filter(n=>options.some(c=>c.mode===mode && c.count===n));
    if (!counts.includes(count)) count=counts[0];
    $("counts").innerHTML=counts.map(n=>'<button data-count="'+n+'" aria-pressed="'+(n===count)+'">'+n+'</button>').join("") || "—";
    const difficulty=$("difficulty"), prior=difficulty.value;
    const choices=Object.keys(levels).filter(d=>options.some(c=>c.mode===mode && c.count===count && c.difficulty===d));
    difficulty.replaceChildren(...(choices.length?choices.map(d=>new Option(levels[d],d)):[new Option("Unavailable","")]));
    difficulty.disabled=!choices.length;
    if (choices.includes(prior)) difficulty.value=prior;
    $("availability").textContent=options.length?"":caps.version?"Quiz generation isn’t available for this subject.":"Quiz generation isn’t connected yet. You can still explore your syllabus.";
    summary();
}

async function run(label,fn) {
    if (busy) return;
    busy=true;
    $("notice").hidden=true;
    $("busy").textContent=label;$("busy").hidden=false;
    const focus=document.activeElement;
    for (const el of document.querySelectorAll("#quiz > section,#views")) el.inert=true;
    try { await fn(); }
    catch(error) {
        $("notice").hidden=false;
        $("notice").textContent=error.status===409?"Your attempt has changed. Reopen it from Previous attempts.":error.message;
        if (error.status===401) $("notice").insertAdjacentHTML("beforeend",' <a href="/login.html">Sign in</a>');
        else if (!subjects) $("notice").insertAdjacentHTML("beforeend",' <a href="/quiz.html">Try again</a> · <a href="/profile.html">Profile</a>');
        $("notice").scrollIntoView({block:"nearest"});
    } finally {
        busy=false;
        $("busy").hidden=true;
        for (const el of document.querySelectorAll("#quiz > section,#views")) el.inert=false;
        if (focus?.isConnected) focus.focus({preventScroll:true});
        summary();
    }
}
function show(view) {
    $("views").hidden=view==="workspace";
    for (const button of $("views").children) {
        if (button.dataset.view===view) button.setAttribute("aria-current","page");
        else button.removeAttribute("aria-current");
    }
    $("setup").hidden=view!=="setup";
    $("workspace").hidden=view!=="workspace";
    $("library").hidden=!["history","bank"].includes(view);
    window.scrollTo(0,0);
}
function open(a) {
    show("workspace");
    workspace(a, {run,feature,home:()=>show("setup"),create});
}
async function create(spec,source) {
    const body=source||spec;
    const key=JSON.stringify(body);
    if (key!==lastPayload) {retryKey=crypto.randomUUID();lastPayload=key;}
    const data=await send("/attempts",body,"POST",retryKey);
    const active=attempt(data,spec);
    if (source?.saved_ids) {
        if (active.mode!=="practice" || active.questions.length!==source.saved_ids.length ||
            !active.questions.every(q=>source.saved_ids.includes(q.id))) throw new Error("Revision questions didn’t match your selection.");
    }
    lastPayload=null;
    open(active);
}
$("views").onclick=e=>{
    const view=e.target.dataset.view;
    if (!view) return;
    show(view);$("notice").hidden=true;
    if (view!=="setup") run("Loading…",()=>library(view,{run,feature,open,create}));
};
$("modes").onclick=e=>{const b=e.target.closest("[data-mode]");if(b){mode=b.dataset.mode;configure();}};
$("counts").onclick=e=>{if(e.target.dataset.count){count=Number(e.target.dataset.count);configure();}};
$("difficulty").onchange=summary;
subject.onchange=()=>{loadTopics(subject.value);configure();};
$("reset").onclick=()=>{
    if (!subjects) return;
    mode=count=undefined;subject.selectedIndex=0;$("difficulty").selectedIndex=0;
    $("notice").hidden=true;subject.onchange();
};
$("generate").onclick=()=>run("Generating your quiz…",()=>create(payload()));

run("Loading your subjects…",async()=>{
    try {subjects=await curriculum();}
    catch(error) {
        $("context").textContent="Choose a subject and syllabus topics to practise.";
        subject.replaceChildren(new Option("Subjects unavailable",""));
        $("modules").innerHTML='<p class="empty">Your syllabus needs a signed-in profile.</p>';
        $("availability").textContent="Sign in to choose quiz settings.";throw error;
    }
    subject.replaceChildren(...Array.from(subjects,([code,name])=>new Option(name,code)));
    subject.disabled=false;
    const options=read("/capabilities").then(data=>{caps={...capabilities(data),version:1};})
        .catch(error=>{
            if (error.status===401) throw error;
            if (error.status!==404) {
                $("notice").innerHTML='Quiz options couldn’t load. <a href="/quiz.html">Retry</a>';
                $("notice").hidden=false;
            }
        });
    await Promise.all([options,loadTopics(subject.value)]);
    const supported=Array.from(subjects.keys()).find(code=>caps.configurations.some(c=>c.subject_id===code));
    if (supported && supported!==subject.value) {subject.value=supported;await loadTopics(supported);}
    configure();
});
