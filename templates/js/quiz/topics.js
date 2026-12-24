import {$,esc,id,text,requireData,request} from "./api.js";

export async function curriculum() {
    const {profile,user}=await request("/api/auth/me");
    const semester=profile?.semester;
    const courses=profileCurriculum[semester];
    $("avatar").textContent=(profile?.full_name || user?.email || "N").trim()[0].toUpperCase();
    if (!courses) return new Map();
    if ((profile.branch && !["CSE","Computer Science and Engineering"].includes(profile.branch)) ||
        (profile.scheme && String(profile.scheme)!=="2024")) {
        throw new Error("There’s no syllabus for this branch and scheme yet.");
    }
    $("context").textContent="KTU 2024 · Computer Science and Engineering · Semester "+semester;
    const subjects=new Map(courses.required.flatMap(([codes,name,choices])=>
        choices || codes.split(" / ").map(code=>[code,name])));
    if (profile.university) $("context").textContent=profile.university+" · "+$("context").textContent;
    if (courses.slots?.length) {
        const {electives}=await request("/api/planner/electives/"+semester);
        for (const slot of courses.slots) {
            const course=electives[slot];
            if (course?.code) subjects.set(course.code,course.name);
        }
    }
    return subjects;
}


// Some syllabus tables only label a module by its first section.
export function moduleTitle(module) {
    return module.title || module.name || module.topics[0].name.split(/\s*:-|\s+-\s+|[;,]/)[0].trim() || module.topics[0].name;
}

// Match quiz.generation's round-robin order, including uncovered modules.
export function distributionFor(topics,count) {
    const totals=new Map(topics.map(t=>[t.module,0]));
    for(let n=0;topics.length && n<count;n++){
        const module=topics[n%topics.length].module;
        totals.set(module,totals.get(module)+1);
    }
    return totals;
}

// Decorative geometric line studies, independent of syllabus content.
export function figure(n) {
    const curves=Array.from({length:22},(_,i)=>{
        const a=i*4;
        switch((n-1)%4) {
            case 0:return '<ellipse cx="80" cy="72" rx="59" ry="24" transform="rotate('+a*2+' 80 72)"/>';
            case 1:return '<path d="M'+(13+a*.42)+' '+(104+a*.35)+' Q74 '+(-86+a*2)+' '+(148-a*.46)+' '+(105-a*.64)+' Z"/>';
            case 2:return '<rect x="35" y="26" width="90" height="90" rx="14" transform="rotate('+a+' 80 71) scale('+(1-i*.026)+') translate('+i*2.8+' '+i*2.4+')"/>';
            default:return '<path d="M8 '+(60+a*.67)+' C65 '+(-80+a*2)+' 91 '+(206-a*2)+' 153 '+(29+a*.67)+'"/>';
        }
    });
    return '<svg class="study" aria-hidden="true" viewBox="0 0 160 145" fill="none" stroke="currentColor" stroke-width=".85">'+curves.join("")+'</svg>';
}

export function tilt(card) {
    const motion=matchMedia("(hover:hover) and (pointer:fine) and (prefers-reduced-motion:no-preference)");
    card.onpointermove=e=>{
        if(!motion.matches||e.pointerType==="touch")return;
        const r=card.getBoundingClientRect();
        card.style.setProperty("--x",(e.clientX-r.left)/r.width-.5);
        card.style.setProperty("--y",(e.clientY-r.top)/r.height-.5);
    };
    card.onpointerleave=card.onpointercancel=()=>{
        card.style.removeProperty("--x");
        card.style.removeProperty("--y");
    };
}

export function topicPicker(update,available) {
    const list=$("modules"),drawer=$("drawer"),search=$("search"),selected=new Map();
    let modules=[],pending,current,expanded=false,visible=[];
    const compact=matchMedia("(max-width:700px)");
    function refresh() {
        for (const card of list.querySelectorAll("[data-module]")) {
            const m=modules.find(m=>m.number===Number(card.dataset.module));
            const count=m.topics.filter(t=>selected.has(t.id)).length;
            card.classList.toggle("picked",count>0);
            card.querySelector(".fraction").textContent=count+" / "+m.topics.length+" topics";
            card.querySelectorAll(".segments i").forEach((bar,i)=>bar.classList.toggle("filled",selected.has(m.topics[i].id)));
        }
        const items=[...selected.values()],size=items.length,num=new Set(items.map(t=>t.module)).size;
        $("count").textContent=size+" topic"+(size===1?"":"s")+" · "+num+" module"+(num===1?"":"s");
        $("selected").textContent=size+" selected";
        $("clear").disabled=!size;
        $("all").disabled=!visible.some(t=>!selected.has(t.id));
        $("none").disabled=!visible.some(t=>selected.has(t.id));
        for(const input of $("topics").querySelectorAll("input")) input.checked=selected.has(input.value);
        const limit=compact.matches?1:3, chips=$("chips");
        if(size<=limit) expanded=false;
        const previous=new Set(Array.from(chips.querySelectorAll("[data-remove]"),b=>b.dataset.remove));
        chips.innerHTML=items.slice(0,expanded?size:limit).map(t=>
            '<button data-remove="'+t.id+'" class="'+(previous.has(t.id)?"":"enter")+'" title="'+esc(t.name)+'" aria-label="Remove '+esc(t.name)+'"><span>'+esc(t.name)+'</span> ×</button>'
        ).join("")+(size>limit?'<button aria-expanded="'+expanded+'" id="more">'+(expanded?"Less":"+"+(size-limit)+" more")+'</button>':"");
        update(items);
    }
    function populate(){
        const query=search.value.toLowerCase().trim();
        visible=[];
        $("topics").innerHTML=modules.map(m=>{
            if(!query && current && current!==m) return "";
            const group="Module "+m.number+" · "+moduleTitle(m);
            const matches=m.topics.filter(t=>group.toLowerCase().includes(query)||t.name.toLowerCase().includes(query));
            if(!matches.length) return "";
            if(!m.unavailable) visible.push(...matches);
            return ((!current||query)?'<h3>'+esc(group)+'</h3>':"")+
                (m.unavailable?'<p>Notes unavailable</p>':"")+matches.map(t=>
                '<label><input type="checkbox" value="'+t.id+'" '+(m.unavailable?"disabled":"")+'>'+esc(t.name)+'</label>').join("");
        }).join("")||'<p>No matching topics. Try another keyword.</p>';
        $("topics").scrollTop=0;
        $("module-name").textContent=query||!current?"Syllabus topics":moduleTitle(current);
        $("module-no").textContent=query||!current?"All modules":"Module "+current.number+(current.unavailable?" · Notes unavailable":"");
        $("all").textContent=query?"Select matches":"Select all";
        $("none").textContent=query?"Deselect matches":"Deselect all";
        refresh();
    }
    function open(m){
        current=m;search.value="";populate();drawer.showModal();
        if(!current) search.focus();
    }
    $("find").onclick=()=>open(null);
    search.oninput=populate;
    $("topics").onchange=e=>{
        const t=visible.find(t=>t.id===e.target.value);
        if(t) e.target.checked?selected.set(t.id,t):selected.delete(t.id);
        refresh();
    };
    $("all").onclick=()=>{visible.forEach(t=>selected.set(t.id,t));refresh();};
    $("none").onclick=()=>{visible.forEach(t=>selected.delete(t.id));refresh();};
    $("clear").onclick=()=>{selected.clear();refresh();};
    $("chips").onclick=e=>{
        const b=e.target.closest("button");
        if(!b)return;
        if(b.id==="more") expanded=!expanded;
        else selected.delete(b.dataset.remove);
        refresh();
        ($("more")||$("chips").querySelector("button")||$("find")).focus();
    };
    compact.addEventListener("change",refresh);
    function wall(){
        list.innerHTML=modules.map(m=>'<button class="module-card" data-module="'+m.number+'" aria-haspopup="dialog">'+
            '<span class="sheet">'+figure(m.number)+'<span class="module-label">Module '+String(m.number).padStart(2,"0")+'</span>'+
            '<strong>'+esc(moduleTitle(m))+'</strong><span class="meter"><span class="fraction"></span>'+
            (m.unavailable?'<span>Notes unavailable</span>':'<span aria-hidden="true">↗</span>')+'</span>'+
            '<span class="segments" aria-hidden="true">'+'<i></i>'.repeat(m.topics.length)+'</span></span></button>').join("");
        [...list.children].forEach((card,i)=>{
            card.onclick=()=>open(modules[i]);
            tilt(card);
        });
        refresh();
    }
    return async function load(code) {
        pending?.abort();
        if(!code){
            modules=[];visible=[];current=null;selected.clear();
            list.replaceChildren();
            refresh();
            return;
        }
        const {signal}=pending=new AbortController();
        modules=[];visible=[];selected.clear();$("find").disabled=true;
        list.innerHTML='<p class="empty">Loading syllabus…</p>';refresh();
        try {
            const data=await request("/api/planner/syllabus/"+encodeURIComponent(code)+"?include=topics",{signal});
            if(signal.aborted)return;
            requireData(Array.isArray(data.modules)&&data.modules.every(m=>Number.isInteger(m.number)&&
                Array.isArray(m.topics)&&m.topics.every(t=>id(t.id)&&text(t.name))));
            const enabled=available(code);
            modules=data.modules.filter(m=>m.topics.length).map(m=>({...m,
                topics:m.topics.map(t=>({...t,module:m.number})),
                unavailable:Array.isArray(enabled)&&!enabled.includes(m.number)}));
            if(!modules.length){list.innerHTML='<p>No numbered syllabus topics available. Choose another course.</p>';return;}
            $("find").disabled=false;wall();
        } catch(error) {
            if(signal.aborted)return;
            list.innerHTML='<p>Syllabus unavailable. <button>Retry</button></p>';
            list.querySelector("button").onclick=()=>load(code);
            if(error.status===401) list.innerHTML='<p><a href="/login.html">Sign in</a> to load the syllabus.</p>';
        }
    };
}