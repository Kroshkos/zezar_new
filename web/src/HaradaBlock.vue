<script setup lang="ts">
export type MapNode={id:string;version:number;level:number;blocked?:boolean;budget?:{planned:number;actual:number;projects:number};parent_id:string|null;slot:number|null;year:number|null;code:string;title:string;description:string;responsible:string;start:string|null;end:string|null;map_status:string|null;notes:string;writable:boolean;edit_sections:string[];extras:Record<string,any>};
const props=defineProps<{center?:MapNode;rows:MapNode[];mirror?:boolean;empty?:boolean}>();
const emit=defineEmits<{select:[node:MapNode];open:[node:MapNode];create:[parent:MapNode,slot:number];swap:[first:string,second:string]}>();
const money=(v:number)=>new Intl.NumberFormat("ru-RU",{style:"currency",currency:"RUB",maximumFractionDigits:2}).format(v/100);
const slots=[1,2,3,4,0,5,6,7,8];
function child(slot:number){return slot===0?props.center:props.rows.find(n=>n.parent_id===props.center?.id&&n.slot===slot)}
function click(slot:number){const n=child(slot);if(n)emit("select",n);else if(props.center?.writable&&slot)emit("create",props.center,slot)}
function double(slot:number){const n=child(slot);if(n)emit("open",n)}
function drag(e:DragEvent,slot:number){const n=child(slot);if(n?.writable&&slot)e.dataTransfer?.setData("text/plain",n.id)}
function drop(e:DragEvent,slot:number){const n=child(slot),from=e.dataTransfer?.getData("text/plain");if(n?.writable&&slot&&from&&from!==n.id)emit("swap",from,n.id)}
</script>
<template>
<div class="h-block" :class="{blank:!center}">
 <div v-for="slot in slots" :key="slot" class="h-cell" :class="{center:slot===0,filled:!!child(slot),vacant:!child(slot)}"
     :draggable="!!(slot&&child(slot)?.writable)" @dragstart="drag($event,slot)" @dragover.prevent @drop.prevent="drop($event,slot)">
  <button class="h-card" :disabled="!child(slot)&&(!center?.writable||!slot)" @click="click(slot)" @dblclick="double(slot)">
   <template v-if="child(slot)"><small>{{child(slot)?.code}} <span v-if="child(slot)?.map_status">· {{child(slot)?.map_status}}</span></small><b>{{child(slot)?.title}}</b><span class="h-desc">{{child(slot)?.description}}</span><span v-if="child(slot)?.budget" class="h-budget">{{money(child(slot)!.budget!.planned)}}</span><span class="h-meta">{{child(slot)?.responsible}} <span v-if="child(slot)?.end"> · {{child(slot)?.end}}</span></span></template>
   <template v-else-if="center&&slot"><small>{{slot}}</small><span class="plus">＋</span></template>
  </button>
  <button v-if="child(slot)&&child(slot)!.level<3" class="h-open" @click="double(slot)">Открыть</button>
 </div>
</div>
</template>
<style scoped>
.h-block{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:3px;background:#cad4de;padding:3px;border-radius:7px;min-width:0}.h-cell{background:var(--pale,#eef3f7);border-radius:4px;position:relative;min-height:112px;min-width:0;overflow:hidden;display:flex;flex-direction:column}.h-cell.center{background:var(--deep,#234560);color:#fff}.h-card{width:100%;height:100%;border:0!important;border-radius:0!important;background:transparent!important;color:inherit!important;text-align:left;padding:8px!important;display:flex;flex-direction:column;align-items:flex-start;gap:4px;white-space:normal;overflow:hidden;min-width:0}.h-card small{font-size:10px;opacity:.8;overflow-wrap:anywhere}.h-card b{font-size:12px;line-height:1.25;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}.h-desc{font-size:11px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}.h-meta{font-size:10px;margin-top:auto;opacity:.8;overflow:hidden}.h-open{font-size:10px!important;padding:2px 4px!important;margin:0 5px 4px auto;background:#fff!important;color:#28435e!important;line-height:1.2;border:0!important}.vacant{background:#f7f9fa}.plus{margin:auto;color:#8095a7;font-size:23px}.blank{opacity:.3}.h-card:focus-visible{outline:2px solid #2187b0;outline-offset:-2px}.h-card:disabled{cursor:default;opacity:1}
.h-budget{font-size:11px;font-weight:700;max-width:100%;overflow-wrap:anywhere}
</style>
