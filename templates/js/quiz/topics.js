import {$,esc,id,text,requireData,request} from "./api.js";

export async function curriculum() {
    const {profile,user}=await request("/api/auth/me");
    const semester=profile?.semester;
    const courses=profileCurriculum[semester];
    $("avatar").textContent=(profile?.full_name || user?.email || "N").trim()[0].toUpperCase();
    if (!courses) throw new Error("Choose a semester in Profile to load your subjects.");
    if ((profile.branch && !["CSE","Computer Science and Engineering"].includes(profile.branch)) ||
        (profile.scheme && String(profile.scheme)!=="2024")) {
        throw new Error("There’s no syllabus for this branch and scheme yet.");
    }
    $("context").textContent="KTU 2024 · Computer Science and Engineering · Semester "+semester;
    const subjects=new Map(courses.required.flatMap(([codes,name,choices])=>
        choices || codes.split(" / ").map(code=>[code,name])));
    if (courses.slots?.length) {
        try {
            const {electives}=await request("/api/planner/electives/"+semester);
            for (const slot of courses.slots) {
                const course=electives[slot];
                if (course?.code) subjects.set(course.code,course.name);
            }
        } catch (error) {
            if (error.status===401) throw error;
            $("electives").textContent="Confirmed electives couldn’t load. Refresh to try again.";
        }
    }
    return subjects;
}

export function topicPicker(update,available=()=>null) {
    let modules=[], selected=new Map(), collapsed=new Set(), pending;
    const list=$("modules"), search=$("search");
    function refresh() {
        for (const box of list.querySelectorAll("[data-module]")) {
            const group=modules.find(m=>m.number===Number(box.dataset.module));
            const count=group.topics.filter(t=>selected.has(t.id)).length;
            box.checked=count===group.topics.length;
            box.indeterminate=count>0 && !box.checked;
            box.parentElement.querySelector("small").textContent=count+"/"+group.topics.length;
        }
        for (const box of list.querySelectorAll("[data-topic]")) box.checked=selected.has(box.dataset.topic);
        $("count").textContent=selected.size+" selected";
        $("clear").disabled=!selected.size;
        $("chips").innerHTML=[...selected.values()].map(t=>
            '<button data-remove="'+t.id+'" aria-label="Remove '+esc(t.name)+'" title="'+esc(t.name)+'"><span>'+esc(t.name)+'</span> ×</button>'
        ).join("") || "<p>Choose topics from one or more modules.</p>";
        update([...selected.keys()]);
    }
    function render() {
        const query=search.value.trim().toLowerCase();
        list.innerHTML=modules.map(m=>{
            const name="Module "+m.number;
            const disabled=m.unavailable?" disabled":"";
            const shown=m.topics.filter(t=>name.toLowerCase().includes(query) ||
                ("m"+m.number).includes(query) || t.name.toLowerCase().includes(query));
            if (!shown.length) return "";
            const open=!collapsed.has(m.number);
            return '<div class="group"><div class="module"><input type="checkbox" data-module="'+m.number+
                '" '+disabled+' aria-label="Select all topics in '+name+'"><button aria-expanded="'+open+'" data-toggle="'+m.number+
                '">'+name+(disabled?' (notes unavailable)':'')+'<small></small><span aria-hidden="true">'+(open?"⌃":"⌄")+'</span></button></div>'+
                '<div '+(open?"":"hidden")+'>'+shown.map(t=>'<label><input type="checkbox" data-topic="'+t.id+'"'+disabled+'>'+esc(t.name)+'</label>').join("")+'</div></div>';
        }).join("") || '<p class="empty">No matching topics. Try a different keyword.</p>';
        refresh();
    }
    search.oninput=()=>{collapsed.clear();render();list.scrollTop=0;};
    list.onclick=e=>{
        const button=e.target.closest("button[data-toggle]");
        if (!button) return;
        const n=Number(button.dataset.toggle);
        if (collapsed.has(n)) collapsed.delete(n); else collapsed.add(n);
        render();
        list.querySelector('[data-toggle="'+n+'"]').focus({preventScroll:true});
    };
    list.onchange=e=>{
        const input=e.target;
        const topics=input.dataset.module ? modules.find(m=>m.number===Number(input.dataset.module)).topics :
            modules.flatMap(m=>m.topics).filter(t=>t.id===input.dataset.topic);
        for (const t of topics) {
            if (input.checked) selected.set(t.id,t); else selected.delete(t.id);
        }
        refresh();
    };
    $("clear").onclick=()=>{selected.clear();refresh();};
    $("chips").onclick=e=>{
        const chip=e.target.closest("[data-remove]");
        if (chip) {selected.delete(chip.dataset.remove);refresh();}
    };
    return async function load(code) {
        pending?.abort();
        const {signal}=pending=new AbortController();
        modules=[]; selected.clear(); collapsed.clear(); search.value=""; search.disabled=true;
        list.scrollTop=0; list.innerHTML='<p class="empty">Loading syllabus…</p>';refresh();
        try {
            const data=await request("/api/planner/syllabus/"+encodeURIComponent(code)+"?include=topics",{signal});
            if (signal.aborted) return;
            requireData(Array.isArray(data.modules) && data.modules.every(m=>Number.isInteger(m.number) &&
                Array.isArray(m.topics) && m.topics.every(t=>id(t.id) && text(t.name))));
            const enabled=available(code);
            modules=data.modules.filter(m=>m.topics.length).map(m=>({...m,unavailable:Array.isArray(enabled)&&!enabled.includes(m.number)}));
            if (!modules.length) {
                list.innerHTML='<p class="empty">No numbered syllabus topics are available for this subject. Choose another course.</p>';
                return;
            }
            search.disabled=false;render();
        } catch(error) {
            if (signal.aborted) return;
            list.innerHTML='<p class="empty">Syllabus unavailable. <button>Retry</button></p>';
            list.querySelector("button").onclick=()=>load(code);
            if (error.status===401) list.innerHTML='<p class="empty"><a href="/login.html">Sign in</a> to load the syllabus.</p>';
        }
    };
}
