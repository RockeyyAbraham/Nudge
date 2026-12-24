// Node 20+ · node --experimental-default-type=module --test tests/quiz-contract.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { attempt, capabilities } from "../templates/js/quiz/api.js";

// Protocol-only inputs, never shipped in the application or served over HTTP.
const spec = { subject_id:"course", topic_ids:["t1","t2"], count:5, mode:"mock", difficulty:"mixed" };
function draft() {
    const questions = Array.from({length:5}, (_,i)=>({
        id:"q"+i, topic_id:spec.topic_ids[i%2], topic:"T", module:1, prompt:"P",
        options:[{id:"a",text:"A"},{id:"b",text:"B"}], flagged:false, saved:false, answer_id:null
    }));
    return { id:"attempt", version:1, subject_id:"course", subject:"S", mode:"mock", difficulty:"mixed",
        elapsed_seconds:0, status:"active", questions };
}

test("only supported configuration combinations survive discovery", ()=>{
    const c={mode:"mock",difficulty:"hard",subject_id:"course",count:10};
    const result=capabilities({version:1,features:["resume"],configurations:[c,{...c,count:12},{...c,mode:"timed"}]});
    assert.deepEqual(result.configurations,[c]);
    assert(!result.features.has("resume"));
});

test("generated questions must respect topic scope, count, and unique IDs", ()=>{
    attempt(draft(),spec);
    for (const patch of [{topic_id:"outside"},{id:"q2"},{answer_id:"unknown"},{options:[]}]) {
        const a=draft();
        Object.assign(a.questions[0],patch);
        assert.throws(()=>attempt(a,spec));
    }
    assert.throws(()=>attempt(draft(),{...spec,count:10}));
});

test("reject leaked mock feedback and option keys", ()=>{
    const a=draft();
    a.questions[0].options[0].is_correct=true;
    assert.throws(()=>attempt(a));
    const b=draft();
    b.questions[0].feedback={correct_id:"a",explanation:"E"};
    b.questions[0].answer_id="a";
    assert.throws(()=>attempt(b));
});

test("checked practice responses stay locked across updates", ()=>{
    const a=draft();
    a.mode="practice";
    a.questions[0].answer_id="a";
    a.questions[0].feedback={correct_id:"a",explanation:"E"};
    attempt(a);
    const b=structuredClone(a);
    b.version++;
    b.questions[0].flagged=true;
    attempt(b,null,a);
    b.questions[0].answer_id="b";
    assert.throws(()=>attempt(b,null,a));
});

test("final review requires complete per-question feedback and topic breakdown", ()=>{
    const a=draft();
    a.status="submitted";
    a.questions.forEach(q=>q.feedback={correct_id:"a",explanation:"E"});
    a.result={score_percent:0,correct:0,incorrect:0,unanswered:5,
        topics:[{topic_id:"t1",total:3,correct:0},{topic_id:"t2",total:2,correct:0}]};
    attempt(a);
    a.result.topics.pop();
    assert.throws(()=>attempt(a));
});

import { moduleTitle, distributionFor } from "../templates/js/quiz/topics.js";

test("module labels prefer syllabus headings and preserve complete topic text",()=>{
    const name="Introduction to ML :- Machine Learning vs; Traditional Programming";
    const module={topics:[{name}]};
    assert.equal(moduleTitle(module),"Introduction to ML");
    assert.equal(moduleTitle({...module,title:"Introduction"}),"Introduction");
    assert.equal(module.topics[0].name,name);
});

test("question distribution matches generation order and leaves excess modules at zero",()=>{
    const selected=[2,1,2,3].map(module=>({module}));
    assert.deepEqual([...distributionFor(selected,5)],[[2,3],[1,1],[3,1]]);
    assert.deepEqual([...distributionFor(selected,2)],[[2,1],[1,1],[3,0]]);
    assert.equal(distributionFor([],10).size,0);
});