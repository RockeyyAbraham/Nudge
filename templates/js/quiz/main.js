import {$,esc,modes,levels,capabilities,attempt,read,send,request} from "./api.js";
import {curriculum,topicPicker,distributionFor,figure,tilt} from "./topics.js";
import {workspace,library} from "./workspace.js";

const theme=matchMedia("(prefers-color-scheme: light)");
function syncTheme() {
    document.body.dataset.theme=document.documentElement.dataset.theme || (theme.matches?"light":"dark");
}
syncTheme();
theme.addEventListener("change",syncTheme);
new MutationObserver(syncTheme).observe(document.documentElement,{attributes:true,attributeFilter:["data-theme"]});

let caps={features:new Set(),configurations:[]}, topics=[], mode, count, busy=false;
let retryKey, lastPayload;
const feature=name=>caps.features.has(name);
const subject=$("subject");
const loadTopics=topicPicker(items=>{topics=items;summary();},code=>caps.modules?.[code]);
const config=()=>caps.configurations.filter(c=>c.subject_id===subject.dataset.code);
const payload=()=>({subject_id:subject.dataset.code,topic_ids:topics.map(t=>t.id),count,mode,difficulty:$("difficulty").value});
function summary() {
    const spec=payload();
    const distribution=distributionFor(topics,count);
    $("chosen").textContent=subject.textContent+" · "+topics.length+" selected";
    $("summary").innerHTML=Array.from(distribution,([m,n])=>"<dt>Module "+m+"</dt><dd>"+n+" question"+(n===1?"":"s")+"</dd>").join("");
    $("coverage").textContent=count && topics.length>count ?
        "Only the first "+count+" selected topics will be covered.":"";
    $("configure").disabled=busy||!topics.length||!config().length;
    $("generate").disabled=busy || !topics.length || !config().some(c=>
        c.mode===mode && c.count===count && c.difficulty===spec.difficulty);
}
function configure() {
    const options=config();
    $("options").hidden=!options.length;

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
    const generating=$("config").open;
    $("issue").hidden=true;
    const generate=$("generate");
    if(generating){
        generate.textContent=label;
        generate.disabled=true;
        $("options").inert=true;
    } else $("busy").textContent=label;
    const delay=setTimeout(()=>{$("busy").hidden=generating;},350);
    const focus=document.activeElement;
    const previousAction=focus?.dataset?.do;
    for (const el of document.querySelectorAll("#quiz > section,#views")) el.inert=true;
    try { await fn(); }
    catch(error) {
        const alert=generating?$("issue"):$("notice");
        alert.hidden=false;
        alert.textContent=error.status===409?"Your attempt has changed. Reopen it from Past attempts.":error.message;
        if (error.status===401) alert.insertAdjacentHTML("beforeend",' <a href="/login.html">Sign in</a>');
        else if (!subjects) $("notice").insertAdjacentHTML("beforeend",' <a href="/quiz.html">Try again</a> · <a href="/profile.html">Profile</a>');
        alert.scrollIntoView({block:"nearest"});
    } finally {
        clearTimeout(delay);
        busy=false;
        $("options").inert=false;
        generate.textContent=$("issue").hidden?"Generate quiz":"Retry generation";
        $("busy").hidden=true;
        for (const el of document.querySelectorAll("#quiz > section,#views")) el.inert=false;
        if (focus?.isConnected && !focus.closest("[hidden],dialog:not([open])")) focus.focus({preventScroll:true});
        else if (!$("workspace").hidden) {
            const target=previousAction && $("workspace").querySelector('[data-do="'+previousAction+'"]');
            (target||$("workspace").querySelector(".prompt, h1"))?.focus({preventScroll:true});
        }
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
    $("config").close();
    show("workspace");
    workspace(a, {run,feature,home:()=>{show("setup");refreshResume();},create});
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
$("modes").onclick=e=>{const b=e.target.closest("[data-mode]");if(b){mode=b.dataset.mode;configure();$("modes").querySelector("[aria-pressed=true]").focus();}};
$("counts").onclick=e=>{if(e.target.dataset.count){count=Number(e.target.dataset.count);configure();$("counts").querySelector("[aria-pressed=true]").focus();}};
$("difficulty").onchange=summary;

for(const dialog of [$("drawer"),$("config")]){
    dialog.oncancel=e=>{if(busy)e.preventDefault();};
    dialog.onclick=e=>{
        if(busy)return;
        const r=dialog.getBoundingClientRect();
        if(e.target.closest("[data-close]")||(e.target===dialog && (e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)))dialog.close();
    };
}
$("configure").onclick=()=>{
    $("issue").hidden=true;$("generate").textContent="Generate quiz";
    summary();$("config").showModal();
};
async function refreshResume(){
    const button=$("resume");
    button.hidden=true;
    if(!feature("resume"))return;
    try {
        const latest=(await read("/attempts")).attempts.find(a=>a.status==="active");
        if(!latest)return;
        button.title=latest.subject;
        button.onclick=()=>run("Resuming quiz…",async()=>open(attempt(await read("/attempts/"+encodeURIComponent(latest.id)))));
        button.hidden=false;
    } catch { /* Past attempts handles history errors and retries. */ }
}
$("generate").onclick=()=>run("Generating your quiz…",()=>create(payload()));

const gallery=$("gallery");
const wall=$("wall");
const cards=$("subjects");
const status=$("subject-status");
let selectedCard;

function showSubjects(){
    wall.hidden=true;
    gallery.hidden=false;
    subject.textContent="";
    delete subject.dataset.code;
    loadTopics(null);
    selectedCard.focus();
}

$("back").onclick=()=>{
    if(!topics.length) return showSubjects();
    const dialog=$("discard");
    dialog.returnValue="";
    dialog.showModal();
};
$("discard").onclose=()=>{
    if($("discard").returnValue==="discard") showSubjects();
};

function explore(card,code,name){
    if(document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches){
        document.startViewTransition(()=>openWall(card,code,name));
    } else {
        openWall(card,code,name);
    }
}

function openWall(card,code,name){
    selectedCard=card;
    subject.dataset.code=code;
    subject.textContent=name;
    gallery.hidden=true;
    wall.hidden=false;
    configure();
    loadTopics(code);
    subject.focus();
    window.scrollTo(0,0);
}

function abbreviation(name){
    const words=name.split(/\s+/).filter(word=>!/^(and|of|for|the|in|to|with)$/i.test(word));
    if(words.length<2 || words.length>4 || /[()0-9]/.test(name)) return "";
    return words.map(word=>word[0]).join("").toUpperCase();
}

async function subjectCard([code,name],index){
    const data=await request("/api/planner/syllabus/"+encodeURIComponent(code));
    if(!Array.isArray(data.modules)) throw new Error("Missing syllabus");
    const count=data.modules.length;
    const short=data.abbreviation || abbreviation(name);
    const label=count===0?"No syllabus modules":count+" module"+(count===1?"":"s");
    const card=document.createElement("button");
    card.className="subject-card";
    card.dataset.subject=code;
    card.style.setProperty("--order",Math.min(index,8));
    card.innerHTML='<span class="sheet">'+figure(index+1)+
        '<span class="module-label">'+esc(short)+'</span><strong>'+esc(name)+'</strong>'+
        '<span class="meter"><span>'+label+
        '</span><span aria-hidden="true">↗</span></span></span>';
    card.onclick=()=>explore(card,code,name);
    tilt(card);
    return card;
}

async function loadGallery(){
    status.hidden=true;
    $("context").textContent="Loading your curriculum…";
    cards.setAttribute("aria-busy","true");
    cards.innerHTML='<div class="skeleton" aria-hidden="true"></div>'.repeat(6);
    try {
        const subjects=await curriculum();
        if(!subjects.size){
            cards.replaceChildren();
            $("context").textContent="";
            status.innerHTML='<p>Choose your semester to see your subjects.</p><a href="/profile.html">Open profile</a>';
            status.hidden=false;
            return;
        }
        const results=await Promise.allSettled(Array.from(subjects,subjectCard));
        await capabilitiesReady;
        cards.replaceChildren(...results.filter(r=>r.status==="fulfilled").map(r=>r.value));
        const failed=results.find(r=>r.status==="rejected");
        if(failed) showGalleryError(failed.reason);
    } catch(error){
        cards.replaceChildren();
        $("context").textContent="";
        showGalleryError(error);
    } finally {
        cards.setAttribute("aria-busy","false");
    }
}

function showGalleryError(error){
    if(error.status===401){
        status.innerHTML='<p>Sign in to view your subjects.</p><a href="/login.html">Sign in</a>';
    } else {
        status.innerHTML='<p>Some subjects couldn’t load. Check your connection and try again.</p><button>Retry</button>';
        status.querySelector("button").onclick=loadGallery;
    }
    status.hidden=false;
}

async function loadCapabilities(){
    try {
        const data=await read("/capabilities");
        caps={...capabilities(data),modules:data.modules,version:1};
        refreshResume();
    } catch(error){
        if(error.status!==404 && error.status!==401){
            $("notice").innerHTML='Quiz options couldn’t load. <a href="/quiz.html">Retry</a>';
            $("notice").hidden=false;
        }
    }
}
const capabilitiesReady=loadCapabilities();
loadGallery();
