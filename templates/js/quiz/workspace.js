import {$,esc,id,text,time,modes,read,request,send,attempt,question,requireData} from "./api.js";

const number=n=>String(n+1).padStart(2,"0");
const context=q=>"Module "+q.module+" · "+esc(q.topic);
const savedButton=q=>'<button class="save" aria-pressed="'+q.saved+'" data-save="'+q.id+'">'+
    (q.saved?"✓ Saved to revision":"Save to revision")+"</button>";
const answer=(q,key)=>esc(q.options.find(o=>o.id===key)?.text || "Unanswered");
const line=(name,value)=>"<dt>"+name+"</dt><dd>"+value+"</dd>";
const heading=(question,index)=>'<p class="muted">'+context(question)+'</p><h2 class="prompt">'+
    (index===undefined?"":number(index)+" · ")+esc(question.prompt)+'</h2><div data-content="'+question.id+'"></div>';

function math(source) {
    const doc=new DOMParser().parseFromString(source,"application/xml");
    const tags=new Set("math mrow mi mn mo mtext mfrac msqrt mroot msub msup msubsup munder mover munderover mtable mtr mtd".split(" "));
    function clean(node) {
        if (node.nodeType===3) return document.createTextNode(node.data);
        if (!tags.has(node.localName)) throw new Error("Unsupported formula");
        const out=document.createElementNS("http://www.w3.org/1998/Math/MathML",node.localName);
        out.append(...Array.from(node.childNodes,clean));
        return out;
    }
    return clean(doc.documentElement);
}
function content(root,questions) {
    for (const box of root.querySelectorAll("[data-content]")) {
        const q=questions.find(item=>item.id===box.dataset.content);
        for (const block of q.blocks||[]) {
            const wrap=document.createElement("div");wrap.className="rich";box.append(wrap);
            if (block.type==="code") {
                const pre=document.createElement("pre");pre.textContent=block.text;wrap.append(pre);
            } else if (block.type==="math") {
                try {wrap.append(math(block.mathml));} catch {wrap.textContent="Formula unavailable";}
            } else if (block.type==="table") {
                const table=document.createElement("table");
                block.rows.forEach((row,i)=>{
                    const tr=table.insertRow();
                    for (const value of row) {
                        const cell=document.createElement(i?"td":"th");cell.textContent=value;tr.append(cell);
                    }
                });
                wrap.append(table);
            } else {
                wrap.textContent=block.alt;
                NudgeSession.fetch("/api/quiz/media/"+block.media_id).then(async response=>{
                    if (!response.ok) return;
                    const blob=await response.blob();
                    if (!wrap.isConnected || !/^image\/(png|jpeg|webp)$/.test(blob.type)) return;
                    const img=new Image();
                    img.alt=block.alt;img.onload=img.onerror=()=>URL.revokeObjectURL(img.src);
                    img.src=URL.createObjectURL(blob);wrap.replaceChildren(img);
                }).catch(()=>{wrap.textContent=block.alt+" · Diagram unavailable";});
            }
        }
    }
}
function review(q,index,save) {
    const f=q.feedback;
    return '<article class="review">'+heading(q,index)+
        (f?'<p>Your answer · '+answer(q,q.answer_id)+'</p><p class="correct">Correct answer · '+answer(q,f.correct_id)+'</p><p>'+esc(f.explanation)+'</p>':
        q.options.map(o=>'<p>'+esc(o.text)+'</p>').join(""))+(save?savedButton(q):"")+"</article>";
}
async function bookmark(q) {
    const result=await send("/saved/"+q.id,{},q.saved?"DELETE":"PUT");
    requireData(result.saved===!q.saved);
    q.saved=result.saved;
}

export function workspace(initial,{run,feature,home,create}) {
    const root=$("workspace");
    let a=initial, i=0, timer, started=Date.now(), expanded=false;
    const hints=new Map();
    const practice=a.mode==="practice", canSave=feature("bank");
    const elapsed=()=>a.elapsed_seconds+Math.floor((Date.now()-started)/1000);
    const spec={mode:a.mode,subject_id:a.subject_id,count:a.questions.length,difficulty:a.difficulty,
        topic_ids:[...new Set(a.questions.map(q=>q.topic_id))]};
    function render() {
        clearInterval(timer);
        if (a.status==="submitted") {results();return;}
        const q=a.questions[i], total=a.questions.length;
        const answered=a.questions.filter(t=>t.answer_id!==null).length;
        const flags=a.questions.filter(t=>t.flagged).length;
        const f=practice && q.feedback;
        root.innerHTML='<div class="row heading"><div><h1>'+esc(a.subject)+'</h1><p>'+modes[a.mode]+
            ' · Question '+(i+1)+' of '+total+'</p></div><div class="actions"><time id="clock"></time>'+
            (feature("resume")?'<button data-do="home">Exit to quizzes</button>':'')+
            '<button class="toggle" aria-expanded="'+expanded+'" aria-controls="navigator" data-do="toggle">Questions</button></div></div>'+
            '<div class="split live"><div class="question"><progress aria-label="Questions answered" value="'+answered+'" max="'+total+'"></progress>'+
            heading(q)+'<div role="group" aria-label="Answer choices" class="answers">'+q.options.map((o,n)=>{
                const chosen=o.id===q.answer_id;
                const state=f?(o.id===f.correct_id?"correct":chosen?"incorrect":""):"";
                return '<button data-answer="'+o.id+'" aria-pressed="'+chosen+'" class="'+state+'" '+(f?"disabled":"")+'><b>'+
                    String.fromCharCode(65+n)+'</b><span>'+esc(o.text)+'</span></button>';
            }).join("")+'</div>'+
            (f?'<div class="feedback" role="status"><strong class="'+(q.answer_id===f.correct_id?'correct">Correct':'incorrect">Incorrect')+
                '</strong><p>Correct answer · '+answer(q,f.correct_id)+'</p><p>'+esc(f.explanation)+'</p></div>':
                hints.has(q.id)?'<div class="feedback" role="status">'+esc(hints.get(q.id))+'</div>':"")+
            '<div class="actions utility"><button data-do="flag" aria-pressed="'+q.flagged+'">'+(q.flagged?"⚑ Flagged for review":"⚐ Flag for review")+'</button>'+
            (practice && !f && feature("hints")?'<button data-do="hint">Hint</button>':"")+
            (!q.answer_id?'<button class="link" data-do="skip">Skip</button>':"")+'</div>'+
            '<div class="row controls"><button data-do="prev" '+(!i?"disabled":"")+'>Previous</button><div class="actions">'+
            (practice&&!f?'<button class="primary" data-do="check" '+(!q.answer_id?"disabled":"")+'>Check answer</button>':"")+
            (i+1<total?'<button data-do="next">Next →</button>':'<button data-do="finish">Finish quiz</button>')+
            '</div></div></div><aside id="navigator" class="'+(expanded?"expanded":"")+'"><h2>Questions</h2><div class="grid">'+
            a.questions.map((t,n)=>'<button data-index="'+n+'" class="'+(t.answer_id?"answered ":"")+(t.flagged?"flagged":"")+
                '" aria-current="'+(i===n)+'" aria-label="Question '+(n+1)+(t.answer_id?", answered":", unanswered")+(t.flagged?", flagged":"")+'">'+number(n)+'</button>').join("")+
            '</div><dl>'+line("Answered",answered)+line("Remaining",total-answered)+line("Flagged",flags)+'</dl>'+
            (canSave?savedButton(q):"")+'<button class="wide" data-do="finish">Finish quiz</button></aside></div>';
        content(root,[q]);
        const tick=()=>{$("clock").textContent=time(elapsed());};
        tick();timer=setInterval(tick,1000);
    }
    function results() {
        const r=a.result;
        root.innerHTML='<div class="row heading"><div><h1>'+esc(a.subject)+'</h1><p>Quiz results · '+time(a.elapsed_seconds)+'</p></div>'+
            '<div class="actions"><button data-do="home">Back to quizzes</button>'+
            (feature("retry")?'<button data-do="retry" class="primary">Retry quiz</button>':"")+'</div></div>'+
            '<div class="split"><section><h2>Answer review</h2>'+a.questions.map((q,n)=>review(q,n,canSave)).join("")+
            '</section><aside><h2 class="score">'+r.score_percent+'%</h2><dl>'+line("Correct",r.correct)+line("Incorrect",r.incorrect)+
            line("Unanswered",r.unanswered)+'</dl><h2>By topic</h2><dl>'+r.topics.map(t=>line(context(a.questions.find(q=>q.topic_id===t.topic_id)),t.correct+" / "+t.total)).join("")+'</dl></aside></div>';
        content(root,a.questions);
    }
    async function edit(action,values={}) {
        const data=await send("/attempts/"+a.id+"/"+action,{version:a.version,...values});
        const next=attempt(data,null,a);
        requireData(next.status===(action==="submit"?"submitted":"active"));
        if (action==="check") requireData(next.questions[i].feedback);
        if (action==="answer") requireData(next.questions[i].answer_id===values.answer_id);
        if (action==="flag") requireData(next.questions[i].flagged===values.flagged);
        a=next;started=Date.now();render();
        if (action==="submit") window.scrollTo(0,0);
    }
    function go(n) {i=n;expanded=false;render();window.scrollTo(0,0);}
    root.onclick=e=>{
        const b=e.target.closest("button");if(!b || b.disabled) return;
        const q=a.questions[i], action=b.dataset.do;
        if (b.dataset.save) return run("Updating revision bank…",async()=>{
            await bookmark(a.questions.find(t=>t.id===b.dataset.save));render();
        });
        if (action==="home") {clearInterval(timer);root.replaceChildren();home();return;}
        if (action==="retry") return run("Preparing your retry…",()=>create(spec,{retry_id:a.id}));
        if (a.status!=="active") return;
        if (b.dataset.index) return go(Number(b.dataset.index));
        if (b.dataset.answer && !q.feedback) return run("Saving answer…",()=>edit("answer",{question_id:q.id,answer_id:b.dataset.answer}));
        switch(action) {
            case "toggle": expanded=!expanded;render();break;
            case "prev": go(i-1);break;
            case "next": go(i+1);break;
            case "skip": {
                const next=a.questions.findIndex((t,n)=>n>i && !t.answer_id);
                const first=a.questions.findIndex((t,n)=>n!==i && !t.answer_id);
                if(next!==-1 || first!==-1) {go(next!==-1?next:first);break;}
                if(i+1<a.questions.length) {go(i+1);break;}
                finish();break;
            }
            case "flag": run("Updating flag…",()=>edit("flag",{question_id:q.id,flagged:!q.flagged}));break;
            case "hint": if(practice&&!q.feedback) run("Getting a hint…",async()=>{
                const data=await read("/attempts/"+a.id+"/hints/"+q.id);
                requireData(text(data.hint));hints.set(q.id,data.hint);render();
            });break;
            case "check": if(practice && q.answer_id && !q.feedback) run("Checking answer…",()=>edit("check",{question_id:q.id}));break;
            case "finish": finish();break;
        }
    };
    function finish() {
        const left=a.questions.flatMap((q,n)=>q.answer_id?[]:[n+1]);
        $("finish-summary").textContent=(left.length?left.length+" unanswered ("+left.join(", ")+"). ":"All questions answered. ")+
            a.questions.filter(q=>q.flagged).length+" flagged for review. You can’t change answers after submission.";
        const modal=$("confirm");modal.returnValue="";
        modal.onclose=()=>{if(modal.returnValue==="finish") run("Submitting quiz…",()=>edit("submit"));};
        modal.showModal();
    }
    render();
}

export async function library(view,{run,feature,open,create}) {
    const root=$("library"), bank=view==="bank";
    root.onclick=root.onchange=null;
    root.innerHTML='<h1 class="heading">'+(bank?"Revision bank":"Previous attempts")+'</h1>';
    if (!feature(view)) {
        root.insertAdjacentHTML("beforeend","<p>"+(bank?"Saved questions":"Attempt history")+" will appear here when the Quiz service is connected.</p>");
        return;
    }
    if (!bank) {
        const {attempts}=await read("/attempts");
        requireData(Array.isArray(attempts));
        for (const item of attempts) {
            requireData(id(item.id) && text(item.subject) && Object.hasOwn(modes,item.mode) &&
                ["submitted","active"].includes(item.status) && Number.isFinite(Date.parse(item.started_at)));
            const done=item.status==="submitted";
            root.insertAdjacentHTML("beforeend",'<div class="row record"><div><strong>'+esc(item.subject)+'</strong><p>'+
                modes[item.mode]+' · '+new Date(item.started_at).toLocaleDateString()+' · '+(done?"Submitted":"In progress")+
                '</p></div>'+(done || feature("resume")?'<button data-open="'+item.id+'">'+(done?"Review":"Resume")+'</button>':"")+'</div>');
        }
        if(!attempts.length) root.insertAdjacentHTML("beforeend","<p>No attempts yet.</p>");
        root.onclick=e=>{
            const key=e.target.dataset.open;
            if(key) run("Opening quiz…",async()=>{
                const a=attempt(await read("/attempts/"+key));requireData(a.id===key);open(a);
            });
        };
        return;
    }
    const {questions}=await read("/saved");
    requireData(Array.isArray(questions) && new Set(questions.map(q=>q.id)).size===questions.length);
    for (const q of questions) {
        question(q);
        requireData(id(q.subject_id) && text(q.subject) && q.saved && (!q.feedback ||
            (q.options.some(o=>o.id===q.feedback.correct_id) && text(q.feedback.explanation))));
    }
    root.insertAdjacentHTML("beforeend",'<div class="actions filters"><select aria-label="Filter by subject" id="course"></select>'+
        '<select aria-label="Filter by module" id="module"></select><select aria-label="Filter by topic" id="topic"></select></div>'+
        '<div id="practice"></div><div id="saved"></div>');
    let visible=[];
    function filter(name,items,field,label) {
        const selector=$(name), old=selector.value;
        const choices=new Map(items.map(q=>[String(q[field]),label(q)]));
        selector.replaceChildren(new Option("All "+name+"s",""),...Array.from(choices,([v,l])=>new Option(l,v)));
        if(choices.has(old)) selector.value=old;
        return items.filter(q=>!selector.value || String(q[field])===selector.value);
    }
    function display() {
        visible=filter("course",questions,"subject_id",q=>q.subject);
        visible=filter("module",visible,"module",q=>"Module "+q.module);
        visible=filter("topic",visible,"topic_id",q=>q.topic);
        const ready=visible.filter(q=>q.can_practise===true);
        $("practice").innerHTML=feature("saved_practice") && ready.length ?
            '<button class="primary" id="start-saved">Practise saved questions ('+Math.min(30,ready.length)+')</button>':"";
        $("saved").innerHTML=visible.map(q=>'<details class="record"><summary>'+esc(q.subject)+' · '+context(q)+
            '<p>'+esc(q.prompt)+'</p></summary>'+review(q,undefined,true)+'</details>').join("") || "<p>No saved questions here yet.</p>";
        for (const row of $("saved").children) row.ontoggle=()=>{
            if(row.open && !row.dataset.loaded) {content(row,visible);row.dataset.loaded="true";}
        };
        if ($("start-saved")) $("start-saved").onclick=()=>run("Preparing practice…",()=>create(null,{saved_ids:ready.slice(0,30).map(q=>q.id)}));
    }
    root.onchange=display;
    root.onclick=e=>{
        const key=e.target.dataset.save;
        if (key) run("Removing bookmark…",async()=>{
            const index=questions.findIndex(q=>q.id===key);
            await bookmark(questions[index]);questions.splice(index,1);display();
        });
    };
    display();
}
