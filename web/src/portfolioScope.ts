/** Pure functions shared by all portfolio views. Inputs are already server-scoped. */
export type Row=Record<string,any>;
export function within(nodes:Map<string,Row>,id:string,ancestor:string):boolean{
 if(!ancestor)return true;
 const seen=new Set<string>();let n=nodes.get(id);
 while(n&&!seen.has(n.id)){if(n.id===ancestor)return true;seen.add(n.id);n=nodes.get(n.parent_id)}
 return false;
}
export function itemsForTask(items:Row[],taskId:string):Row[]{
 if(!taskId)return items;
 if(!items.some(i=>i.id===taskId&&i.kind==="task"))return [];
 const children=new Set([taskId]);let changed=true;
 while(changed){changed=false;for(const i of items)if(children.has(i.parent_id)&&!children.has(i.id)){children.add(i.id);changed=true}}
 const task=items.find(i=>i.id===taskId);
 return items.filter(i=>children.has(i.id)||i.id===task?.parent_id);
}
export function issuesForTask(issues:Row[],links:Row[],items:Row[],taskId:string):Row[]{
 if(!taskId)return issues;
 const ids=new Set(items.map(i=>i.id));
 const linked=new Set(links.filter(l=>ids.has(l.milestone_id)).map(l=>l.issue_id));
 return issues.filter(i=>linked.has(i.id));
}
export function membersForTask(members:Row[],items:Row[],taskId:string):Row[]{
 if(!taskId)return members;
 const assigned=new Set(items.filter(i=>i.kind==="activity").map(i=>i.assignee_id));
 return members.filter(m=>assigned.has(m.account_id));
}
