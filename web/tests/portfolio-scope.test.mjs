import test from "node:test";
import assert from "node:assert/strict";
import {within,itemsForTask,issuesForTask,membersForTask} from "../src/portfolioScope.ts";

const map=new Map([
 ["d",{id:"d",parent_id:null}],["p1",{id:"p1",parent_id:"d"}],
 ["p2",{id:"p2",parent_id:"d"}],["t1",{id:"t1",parent_id:"p1"}],["t2",{id:"t2",parent_id:"p2"}]
]);
const items=[{id:"s",kind:"subgoal",parent_id:null},{id:"t1",kind:"task",parent_id:"s"},
 {id:"t3",kind:"task",parent_id:"s"},{id:"a1",kind:"activity",parent_id:"t1",assignee_id:"u1"},
 {id:"a3",kind:"activity",parent_id:"t3",assignee_id:"u3"},{id:"m1",kind:"milestone",parent_id:"a1"}];
test("all visible map, selected direction, project, task and hidden ancestor",()=>{
 assert.equal(within(map,"p1",""),true);assert.equal(within(map,"p2","d"),true);
 assert.equal(within(map,"t1","p1"),true);assert.equal(within(map,"t2","p1"),false);
 assert.equal(within(map,"p1","inaccessible-root"),false);
});
test("tasks scope activities, milestones, board cards and Gantt rows",()=>{
 assert.equal(itemsForTask(items,"").length,6);
 assert.deepEqual(itemsForTask(items,"t1").map(x=>x.id),["s","t1","a1","m1"]);
 assert.deepEqual(itemsForTask(items,"t2"),[]);
});
test("risk and roster retain project-wide entries, then narrow to linked and assigned",()=>{
 const issues=[{id:"r1"},{id:"r2"}], links=[{milestone_id:"m1",issue_id:"r1"}], members=[{account_id:"u1"},{account_id:"u3"},{account_id:"observer"}];
 assert.equal(issuesForTask(issues,links,items,"").length,2);
 assert.deepEqual(issuesForTask(issues,links,itemsForTask(items,"t1"),"t1"),[{id:"r1"}]);
 assert.equal(membersForTask(members,items,"").length,3);
 assert.deepEqual(membersForTask(members,itemsForTask(items,"t1"),"t1"),[{account_id:"u1"}]);
});
