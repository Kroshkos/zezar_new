<script setup lang="ts">
import { computed, ref, onMounted, nextTick } from "vue";
import Ic from "./Icon.vue";
import {initials} from "./ui";
const documentOrg=ref<HTMLSelectElement>();
const menu=ref(false), initialCard=ref("");
import Operations from "./Operations.vue";
import LocalAccounts from "./LocalAccounts.vue";
import Harada from "./Harada.vue";
import Portfolio from "./Portfolio.vue";
const portfolio=ref<InstanceType<typeof Portfolio>>(), mapView=ref<InstanceType<typeof Harada>>();
const globalPage=ref(""), sectionName=ref("");
const sections=[["Обзор плана","chart"],["Дерево","tree"],["Канбан","board"],["Задачи и проблемы","grid"],["Диаграмма Ганта","calendar"],["Риски","alert"],["Смета","wallet"],["Команда","users"],["Мои мероприятия","check"]];
const haradaEnabled=ref(false), haradaOpen=ref(false), haradaClean=ref(false), initialItem=ref("");
import AcceptanceQueue from "./AcceptanceQueue.vue";
import Bell from "./Bell.vue";
import Planner from "./Planner.vue";
const opened = ref<Space>();
const controller=ref<InstanceType<typeof Planner>>()
const menuTrigger=ref<HTMLButtonElement>()
const sidebar=ref<HTMLElement>()
const mobile=window.matchMedia("(max-width:940px)")
function dismissMenu(){
 if(!menu.value)return
 menu.value=false
 nextTick(()=>menuTrigger.value?.focus())
}
function toggleMenu(){
 if(menu.value)return dismissMenu()
 menu.value=true
 nextTick(()=>(sidebar.value?.querySelector<HTMLButtonElement>(".sidebtn.active")||sidebar.value?.querySelector<HTMLButtonElement>("button.space"))?.focus())
}
function constrain(e:KeyboardEvent){
 if(!menu.value)return
 const buttons=Array.from(sidebar.value?.querySelectorAll<HTMLElement>("button:not(:disabled)")||[])
 const i=buttons.indexOf(document.activeElement as HTMLElement)
 if(i===-1||(!e.shiftKey&&i===buttons.length-1)||(e.shiftKey&&i===0)){
   e.preventDefault()
   buttons[e.shiftKey?buttons.length-1:0]?.focus()
 }
}
function selectOrg(){menu.value=false;nextTick(()=>documentOrg.value?.focus())}
async function allowed(){return (!controller.value||await controller.value.leave())&&(!portfolio.value||await portfolio.value.leave())&&(!mapView.value||mapView.value.leave())}
let current=location.pathname+location.search
let restoring=false
function route(pid="",tab="",replace=false){
 const q=new URLSearchParams()
 if(opened.value)q.set("workspace",opened.value.id)
 if(pid)q.set("plan",pid)
 if(pid&&tab)q.set("tab",tab)
 const url=q.size?"/?"+q.toString():"/"
 if(current!==url||location.pathname+location.search!==url){
  if(replace||restoring)history.replaceState(null,"",url)
  else history.pushState(null,"",url)
 }
 current=url
}
function enter(space:Space,pid="",tab="",card="",item=""){
 globalPage.value="";sectionName.value=tab;haradaOpen.value=false;initialItem.value=item;
 menu.value=false;initial.value=pid;initialTab.value=tab;initialCard.value=card;opened.value=space
 route(pid,tab)
}
function reset(){
 globalPage.value="";sectionName.value="";opened.value=undefined;initial.value="";initialTab.value="";initialCard.value="";menu.value=false
}
async function openExecution(id:string){
 await run(async()=>{const link=await api("harada/nodes/"+id+"/execution");const space=await api("workspaces/"+link.workspace_id);enter(space,link.plan_id,link.item_id?"Дерево":"Обзор плана","",link.item_id||"");});
}
async function leaveExecution(){await home(true);if(haradaClean.value)haradaOpen.value=true;}
const availableSections=computed(()=>sections.filter(([t])=>t==="Смета"?spaces.value.some(w=>w.permissions.includes("budget:read"))||!!user.value?.operator:t==="Обзор плана"?spaces.value.some(w=>w.permissions.includes("members:write"))||!!user.value?.operator:true));
const eligibleProjects=computed(()=>spaces.value.filter(w=>sectionName.value==="Смета"?w.permissions.includes("budget:read"):sectionName.value==="Обзор плана"?w.permissions.includes("members:write"):true));
async function chooseSection(t:string){
 if(!await allowed())return;
 if(haradaOpen.value&&org.value)await run(async()=>{spaces.value=await all("workspaces")});
 if(t==="Карта"){reset();haradaOpen.value=true;route();return}
 if(t==="Настройки"){reset();haradaOpen.value=false;route();return}
 if(t!=="Обзор плана"){reset();haradaOpen.value=false;globalPage.value="portfolio";sectionName.value=t;route();return}
 if(opened.value&&controller.value&&eligibleFor(opened.value,t)){controller.value.navigate(t);sectionName.value=t;return}
 reset();haradaOpen.value=false;globalPage.value="picker";sectionName.value=t;route();await run(async()=>{spaces.value=await all("workspaces")});
}
function eligibleFor(w:Space,t:string){return t==="Смета"?w.permissions.includes("budget:read"):t==="Обзор плана"?w.permissions.includes("members:write"):true}
async function chooseProject(w:Space){await run(async()=>{const plans=await all("workspaces/"+w.id+"/plans");const p=plans[0];if(!p)throw new Error("У проекта пока нет исполнительного плана");enter(w,p.id,sectionName.value)})}
async function pickAnother(){if(!await allowed())return;const t=sectionName.value;reset();sectionName.value=t;globalPage.value="picker";haradaOpen.value=false;route();}

async function home(force=false){
 if(!force&&!await allowed())return
 reset();route();await run(load)
}
async function restore(){
 if(restoring)return
 restoring=true
 try{
   if(!await allowed()){history.pushState(null,"",current);return}
   reset();ready.value=false
   sessionStorage.removeItem("destination")
   await run(load)
 }finally{restoring=false}
}
function archiveSpace(w:Space){
 if(w.status==="active"&&!confirm("Отправить «"+w.name+"» в архив? Изменения станут недоступны."+(w.type==="sandbox"?" Гости потеряют доступ.":"")))return
 mutate("workspaces/"+w.id+(w.status==="active"?"/archive":"/restore"),{version:w.version})
}
const initial = ref("");
const initialTab=ref("");
type User = {
  id: string;
  display_name: string;
  operator: boolean;
  impersonating: boolean;
  tenant_id: string | null;
  csrf_token: string;
  harada_clean?:boolean;
  auth_method?: string;
  password_change_required?: boolean;
};
type Org = {
  id: string;
  name: string;
  org_role: string;
  quota_workspaces: number;
  timezone: string;
};
type Space = {
  id: string;
  name: string;
  version: number;
  type: string;
  status: string;
  permissions: string[];
};
type Login = { id: string; current: boolean; ip: string; user_agent: string };
type Applicant = { account_id: string; display_name: string; version: number };
const user = ref<User>(),
  org = ref<Org>(),
  orgs = ref<Org[]>([]),
  spaces = ref<Space[]>([]),
  sessions = ref<Login[]>([]),
  pending = ref<Applicant[]>([]);
const error = ref(""),
  ready = ref(false),
  name = ref(""),
  kind = ref("project"),
  company = ref(""),
  inviteLink = ref(""),
  email = ref("");
const types: Record<string, string> = {
  project: "Проект",
  team: "Команда",
  sandbox: "Песочница",
};
const admin = computed(
  () => user.value?.operator || org.value?.org_role === "org_admin",
);
const login = "/api/v1/auth/yandex/login" + location.search;
const origin = location.origin;
const localLogin=ref(""), localPassword=ref(""), currentPassword=ref(""), newPassword=ref(""), confirmPassword=ref(""), authBusy=ref(false);
async function signIn(){
 if(authBusy.value)return;
 authBusy.value=true;
 await run(async()=>{
  try{
   const csrf=await fetch("/api/v1/auth/password/csrf");
   if(!csrf.ok)throw new Error("Не удалось начать вход");
   const {csrf_token}=await csrf.json();
   const res=await fetch("/api/v1/auth/password/login",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf_token},body:JSON.stringify({login:localLogin.value,password:localPassword.value})});
   if(!res.ok)throw new Error((await res.json()).message||"Не удалось войти");
   localLogin.value="";
   await load();
  }finally{localPassword.value=""}
 });
 authBusy.value=false;
}
async function changePassword(){
 if(authBusy.value)return;
 if(newPassword.value!==confirmPassword.value){error.value="Новые пароли не совпадают";return}
 authBusy.value=true;
 await run(async()=>{
  try{
   await api("auth/password/change","POST",{current_password:currentPassword.value,new_password:newPassword.value});
   await load();
  }finally{currentPassword.value="";newPassword.value="";confirmPassword.value=""}
 });
 authBusy.value=false;
}
const banner = ref("");
const goHome = () => location.assign("/");
async function api(path: string, method = "GET", body?: unknown) {
  const r = await fetch("/api/v1/" + path, {
    method,
    body: body instanceof File ? body : JSON.stringify(body),
    headers: {
      "Content-Type":
        body instanceof File ? "application/octet-stream" : "application/json",
      "X-CSRF-Token": user.value?.csrf_token || "",
    },
  });
  if (r.status === 401) {
    user.value = undefined;
    throw new Error("Войдите, чтобы продолжить.");
  }
  const data = r.status === 204 ? null : await r.json();
  if (!r.ok)
    throw Object.assign(new Error(data.message), {
      details: data.details,
      status: r.status,
    });
  return data;
}
async function all(path: string) {
  const out = [];
  while (true) {
    const d = await api(path + "?offset=" + out.length);
    out.push(...d.items);
    if (!d.items.length || out.length >= d.total) return out;
  }
}
async function load() {
  org.value = undefined;
  haradaEnabled.value=false;haradaOpen.value=false;globalPage.value="";sectionName.value="";
  spaces.value = [];
  pending.value = [];
  inviteLink.value = "";
  user.value = await api("me");
  haradaClean.value=!!user.value?.harada_clean;
  if(user.value?.password_change_required){reset();orgs.value=[];sessions.value=[];return;}
  const invite = location.hash.slice(1) || sessionStorage.getItem("invite");
  if (invite && /^[\w-]+$/.test(invite)) {
    sessionStorage.removeItem("invite");
    history.replaceState(null, "", "/");
    await api("invites/" + invite + "/accept", "POST");
    user.value = await api("me");
  }
  const incoming = new URLSearchParams(
    sessionStorage.getItem("destination") || location.search,
  );
  const orgId = incoming.get("org");
  if (
    orgId &&
    orgId !== user.value?.tenant_id &&
    /^[a-f0-9]{32}$/.test(orgId) &&
    confirm("Переключиться в организацию из уведомления?")
  ) {
    await api("orgs/switch", "POST", { tenant_id: orgId });
    user.value = await api("me");
  }
  orgs.value = await all(user.value?.operator ? "operator/orgs" : "orgs");
  if (user.value?.tenant_id) {
    org.value = await api("orgs/current");
    haradaEnabled.value=(await api("harada/status")).enabled;
    if(haradaEnabled.value&&!user.value?.operator&&!incoming.has("workspace")){haradaOpen.value=haradaClean.value||(await api("harada/anchors")).items.length>0}
    spaces.value = await all("workspaces");
    if (incoming.has("workspace")) {
      sessionStorage.removeItem("destination");
      const match = spaces.value.find(
        (x) => x.id === incoming.get("workspace"),
      );
      if (match) {
        opened.value = match;
        initial.value = incoming.get("plan") || "";
        initialTab.value=incoming.get("tab")||"";sectionName.value=initialTab.value;
      }
      route(initial.value,initialTab.value,true)
    }else current=location.pathname+location.search
    if (admin.value) pending.value = await all("pending");
  }
  sessions.value = user.value?.impersonating ? [] : await all("auth/sessions");
}
async function run(action: () => Promise<unknown>) {
  error.value = "";
  try {
    await action();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    ready.value = true;
  }
}
function mutate(path: string, body?: unknown, method = "POST") {
  return run(async () => {
    await api(path, method, body);
    name.value = "";
    company.value = "";
    await load();
  });
}
function assign() {
  run(async () => {
    const result = await api(
      "operator/accounts?q=" + encodeURIComponent(email.value),
    );
    const a = result.items.find(
      (x: { email: string }) => x.email === email.value.trim().toLowerCase(),
    );
    if (!a)
      throw new Error("Аккаунт не найден. Сначала пользователь должен войти.");
    await api("operator/orgs/" + org.value?.id + "/admins", "POST", {
      account_id: a.id,
    });
    email.value = "";
    await load();
  });
}
function invite(w: Space, e: Event) {
  const form = new FormData(e.target as HTMLFormElement);
  run(async () => {
    const result = await api("invites", "POST", {
      workspace_id: w.id,
      ws_role: form.get("role"),
      expires_at: new Date(String(form.get("expires"))).toISOString(),
    });
    inviteLink.value = origin + "/#" + result.token;
  });
}
onMounted(() => {
  window.addEventListener("popstate",restore)
  mobile.addEventListener("change",()=>{menu.value=false})
  window.addEventListener("beforeunload",e=>{
    if(controller.value?.dirty()){e.preventDefault();e.returnValue=true}
  })
  if (new URLSearchParams(location.search).has("workspace"))
    sessionStorage.setItem("destination", location.search);
  if (location.hash) sessionStorage.setItem("invite", location.hash.slice(1));
  fetch("/health")
    .then((r) => r.json())
    .then(
      (r) =>
        (banner.value = r.maintenance?.enabled ? r.maintenance.message : ""),
    )
    .catch(() => {});
  run(load);
});
</script>
<template>
<div class="shell" @keydown.esc="dismissMenu" @keydown.tab="constrain">
<button v-if="menu" class="shade" tabindex="-1" @click="dismissMenu" aria-label="Закрыть меню"></button>
<aside ref="sidebar" v-if="user && !user.password_change_required" :class="{open:menu}" id="sidebar">
<div class="brand row"><div class="seal"><svg viewBox="0 0 40 40" fill="currentColor"><path d="M5 22C1 7 22-4 35 12l-4 4c-6-10-19-9-24 6zm5 2c1-14 17-17 22-4l-7 1-3 3 6 1-6 10-5-7v-8l-3 4 1 7-8 3z"/></svg></div>ЦЕЗАРЬ</div>
<button class="space" @click="haradaClean?chooseSection('Настройки'):opened?home():selectOrg()"><Ic n="building"/><span class="col grow"><small>{{org?.name || 'Организация'}}</small><b>{{opened?.name || (haradaClean?'Рабочая область':'Пространства')}}</b></span><Ic n="down"/></button>
<div id="projectnav"></div>
<nav v-if="haradaClean&&haradaEnabled" aria-label="Основное меню"><div class="group">Планирование</div>
<button class="sidebtn" :class="{active:haradaOpen}" @click="chooseSection('Карта')"><Ic n="grid"/>Карта Харада</button>
<button v-for="[t,icon] in availableSections" :key="t" class="sidebtn" :class="{active:!haradaOpen&&sectionName===t}" @click="chooseSection(t)"><Ic :n="icon"/>{{t==='Дерево'?'Мероприятия и вехи':t}}</button>
<div class="group">Управление</div><button class="sidebtn" :class="{active:!haradaOpen&&!opened&&!globalPage}" @click="chooseSection('Настройки')"><Ic n="building"/>Настройки и организация</button>
</nav>
<template v-if="!opened&&!haradaOpen&&!haradaClean"><div class="group">Пространства</div>
<button class="sidebtn" v-for="space in spaces" :key="space.id" @click="enter(space)"><Ic n="folder"/>{{space.name}}</button>
<button class="sidebtn" @click="selectOrg"><Ic n="building"/>Выбрать организацию</button></template>
<div class="foot"><div class="person"><span class="avatar">{{initials(user.display_name)}}</span><span class="col grow"><b>{{user.display_name}}</b><small>{{user.operator?'Оператор':org?.org_role==='org_admin'?'Администратор':org?.org_role==='org_manager'?'Менеджер организации':'Участник'}}</small></span></div>
    <button
      v-if="user?.impersonating"
      @click="mutate('operator/impersonate', undefined, 'DELETE')"
    >
      Завершить просмотр
    </button>
    <button
      v-else-if="user"
      @click="
        run(async () => {
          if(!await allowed())return;
          await api('auth/logout', 'POST');
          goHome();
        })
      "
    >
      Выйти
    </button>
</div></aside>
<main :inert="menu" :class="{guest:!user||user.password_change_required}">
<div class="topbar" v-if="user&&!user.password_change_required">
<div class="row"><button ref="menuTrigger" class="ic mobile" aria-label="Меню" aria-controls="sidebar" :aria-expanded="menu" @click="toggleMenu"><Ic n="menu"/></button>
<button v-if="opened" class="hide" @click="haradaClean?pickAnother():home()">{{haradaClean?"Выбрать проект":"← Пространства"}}</button><Ic v-if="opened" n="right" class="hide"/><span class="trail">{{opened?.name||org?.name||'Цезарь'}}</span></div>
    <Bell
      v-if="user?.tenant_id && !user.impersonating"
      :key="user.tenant_id"
      :api="api"
    />
</div><div class="page">
<p v-if="banner" class="flag" role="status">{{banner}}</p>
    <p aria-live="polite">{{ error }}</p>
    <p v-if="!ready">Загрузка…</p>
    <section v-else-if="!user" class="welcome"><div class="brand row"><div class="seal"><svg viewBox="0 0 40 40" fill="currentColor"><path d="M5 22C1 7 22-4 35 12l-4 4c-6-10-19-9-24 6zm5 2c1-14 17-17 22-4l-7 1-3 3 6 1-6 10-5-7v-8l-3 4 1 7-8 3z"/></svg></div>ЦЕЗАРЬ</div>
      <small>ПРОЕКТНОЕ ПЛАНИРОВАНИЕ</small>
      <h1>Вход в Цезарь</h1>
      <form class="auth-form" @submit.prevent="signIn">
       <label>Логин<input v-model="localLogin" required maxlength="128" autocomplete="username"/></label>
       <label>Пароль<input v-model="localPassword" type="password" required maxlength="128" autocomplete="current-password"/></label>
       <button class="primary" :disabled="authBusy">Войти</button>
      </form>
      <span class="auth-divider">или</span>
      <a :href="login">Войти через Яндекс</a>
      <p>Нет учётной записи или забыли пароль? Обратитесь к оператору.</p>
    </section>
    <section v-else-if="user.password_change_required" class="welcome">
      <h1>Смените временный пароль</h1>
      <p>Здравствуйте, {{user.display_name}}. Для доступа к рабочим пространствам установите свой пароль (не менее 12 символов).</p>
      <form class="auth-form" @submit.prevent="changePassword">
        <label>Временный пароль<input v-model="currentPassword" type="password" required autocomplete="current-password" maxlength="128"/></label>
        <label>Новый пароль<input v-model="newPassword" type="password" required minlength="12" maxlength="128" autocomplete="new-password"/></label>
        <label>Повторите новый пароль<input v-model="confirmPassword" type="password" required minlength="12" maxlength="128" autocomplete="new-password"/></label>
        <button class="primary" :disabled="authBusy">Сохранить пароль и продолжить</button>
      </form>
      <button @click="run(async()=>{await api('auth/logout','POST');goHome()})">Выйти</button>
    </section>
    <Harada ref="mapView" v-else-if="haradaOpen&&haradaEnabled" :api="api" :clean="haradaClean" @close="haradaOpen=false" @execution="openExecution"/>
    <Portfolio v-else-if="globalPage==='portfolio'&&org" :key="org.id+sectionName" ref="portfolio" @section="chooseSection" :tab="sectionName" :api="api" :spaces="spaces" :uid="user.id" :org-role="org.org_role" :timezone="org.timezone" :readonly="user.impersonating"/>
    <section v-else-if="globalPage==='picker'" class="project-picker"><h1>{{sectionName}}</h1><p>Выберите проект, с которым хотите работать.</p><div class="picker-grid"><button v-for="w in eligibleProjects" :key="w.id" class="box project-choice" @click="chooseProject(w)"><span class="symbol"><Ic n="folder"/></span><b>{{w.name}}</b><Ic n="right"/></button></div><p v-if="!eligibleProjects.length">Нет доступных проектов.</p></section>
    <Planner ref="controller" @route="route" @tab="sectionName=$event"
      v-else-if="opened"
      :workspace="opened" :key="opened.id+initial" :harada-clean="haradaClean" :initial-item="initialItem" :uid="user.id" :org-role="org?.org_role||''" :timezone="org?.timezone||'Europe/Moscow'" :initial-card="initialCard" @navigated="dismissMenu"
      :initial="initial"
      :initial-tab="initialTab"
      :api="api"
      :readonly="user.impersonating"
      @close="leaveExecution()"
    />
    <template v-else>
      <h1>{{haradaClean?"Управление Цезарем":"Пространства"}}</h1>
      <button v-if="haradaEnabled" class="primary" @click="haradaOpen=true">Открыть карту Харада</button>
      <div class="home-actions"><Operations
        v-if="admin"
        :key="user.tenant_id || 'platform'"
        :api="api"
        :operator="user.operator"
      />
      <AcceptanceQueue v-if="org?.org_role==='org_admin'||(haradaClean&&spaces.some(w=>w.permissions.includes('accept')))" :api="api" @open="(wid,pid,card)=>{const space=spaces.find(x=>x.id===wid);if(space)enter(space,pid,'Канбан',card)}"/>
      <div class="row wrap" v-if="admin && org">
        <a href="/api/v1/orgs/current/export" download
          >Экспорт организации JSON</a
        >
        <a href="/api/v1/orgs/current/export?format=xlsx" download>XLSX</a>
      </div>
      </div><label class="orgpicker"
        >Организация
        <select
          ref="documentOrg" :value="user.tenant_id || ''"
          :disabled="user.impersonating"
          @change="
            mutate('orgs/switch', {
              tenant_id: ($event.target as HTMLSelectElement).value,
            })
          "
        >
          <option disabled value="">Выберите организацию</option>
          <option v-for="o in orgs" :key="o.id" :value="o.id">
            {{ o.name }}
          </option>
        </select></label
      >
      <LocalAccounts v-if="user.operator" :api="api" :orgs="orgs" :clean="haradaClean"/>
      <details v-if="user.operator">
        <summary>Новая организация</summary>
        <form @submit.prevent="mutate('operator/orgs', { name: company })">
          <input
            aria-label="Название организации"
            required
            v-model.trim="company"
          /><button>Создать организацию</button>
        </form>
      </details>
      <p v-if="!orgs.length && !user.operator">
        Нет активных организаций. Если вы вошли по ссылке организации, дождитесь
        подтверждения и обновите страницу. Иначе запросите ссылку у
        администратора.
      </p>
      <template v-if="org">
        <details v-if="admin && !user.impersonating">
          <summary>
            Доступ к организации · Заявки ({{ pending.length }})
          </summary>
          <p>Ссылка для подачи заявки</p>
          <code>{{ origin }}/api/v1/auth/yandex/login?org_id={{ org.id }}</code>
          <form v-if="user.operator" @submit.prevent="assign">
            <input
              type="email"
              placeholder="Почта администратора"
              aria-label="Почта администратора"
              required
              v-model.trim="email"
            /><button>Назначить администратора</button>
          </form>
          <article v-for="p in pending" :key="p.account_id">
            {{ p.display_name }}
            <button
              v-for="role in ['org_member', 'org_manager']"
              :key="role"
              @click="
                mutate('pending/' + p.account_id + '/approve', {
                  version: p.version,
                  org_role: role,
                })
              "
            >
              {{
                role === "org_manager"
                  ? "Принять менеджером"
                  : "Принять участником"
              }}
            </button>
            <button
              @click="
                mutate('pending/' + p.account_id + '/reject', {
                  version: p.version,
                })
              "
            >
              Отклонить
            </button>
          </article>
        </details>
        <form
          v-if="
            !haradaClean && (admin || org.org_role === 'org_manager') && !user.impersonating
          "
          @submit.prevent="mutate('workspaces', { name, type: kind })"
        >
          <input
            placeholder="Название пространства"
            aria-label="Название пространства"
            required
            v-model.trim="name"
          />
          <select aria-label="Тип пространства" v-model="kind">
            <option v-for="(title, key) in types" :value="key" :key="key">
              {{ title }}
            </option>
          </select>
          <button class="primary">Создать пространство</button>
        </form>
        <p v-if="!haradaClean&&!spaces.length">
          В этой организации пока нет доступных пространств.
        </p>
        <p v-if="inviteLink" role="status">
          Одноразовая ссылка <code>{{ inviteLink }}</code>
        </p>
        <div v-if="!haradaClean" class="spacegrid"><article class="box workspace" v-for="w in spaces" :key="w.id">
          <span class="symbol"><Ic n="folder"/></span><small
            >{{ types[w.type] }} ·
            {{ w.status === "active" ? "Активно" : "В архиве" }}</small
          >
          <h2>{{ w.name }}</h2>
          <button v-if="!haradaClean" class="primary" @click="enter(w)">Открыть планы</button>
          <template v-if="!user.impersonating">
            <button
              v-if="admin&&!haradaClean"
              @click="archiveSpace(w)"
            >
              {{ w.status === "active" ? "В архив" : "Восстановить" }}
            </button>
            <details
              v-if="
                !haradaClean && w.permissions.includes('members:write') &&
                (admin || w.type === 'sandbox')
              "
            >
              <summary>Пригласить по ссылке</summary>
              <form @submit.prevent="invite(w, $event)">
                <select name="role" aria-label="Роль">
                  <template v-if="admin"
                    ><option value="ws_viewer">Наблюдатель</option>
                    <option value="ws_editor">Редактор</option>
                    <option value="ws_manager">Менеджер</option>
                    <option value="ws_commenter">Комментатор</option></template
                  >
                  <option v-if="w.type === 'sandbox'" value="ws_guest">
                    Гость
                  </option>
                </select>
                <label
                  >Действует до
                  <input type="datetime-local" name="expires" required /></label
                ><button>Создать ссылку</button>
              </form>
            </details>
          </template>
        </article></div>
      </template>
      <details v-if="user.auth_method==='password'&&!user.impersonating">
        <summary>Сменить пароль</summary>
        <form class="auth-form" @submit.prevent="changePassword">
          <label>Текущий пароль<input v-model="currentPassword" type="password" required maxlength="128" autocomplete="current-password"/></label>
          <label>Новый пароль<input v-model="newPassword" type="password" required minlength="12" maxlength="128" autocomplete="new-password"/></label>
          <label>Повторите новый пароль<input v-model="confirmPassword" type="password" required minlength="12" maxlength="128" autocomplete="new-password"/></label>
          <button :disabled="authBusy">Сохранить пароль</button>
        </form>
      </details>
      <details v-if="!user.impersonating">
        <summary>Активные сеансы ({{ sessions.length }})</summary>
        <article v-for="s in sessions" :key="s.id">
          {{ s.ip }} · {{ s.user_agent }} <b v-if="s.current"> Текущий сеанс</b
          ><button
            v-else
            @click="mutate('auth/sessions/' + s.id, undefined, 'DELETE')"
          >
            Завершить
          </button>
        </article>
      </details>
    </template>
  </div></main></div>
</template>

<style scoped>
.auth-form{display:grid;gap:14px}.auth-form label{display:grid;gap:6px;text-align:left}.auth-form input{width:100%;box-sizing:border-box;color:#152038;background:white}.auth-divider{text-align:center;color:#c6caec}.welcome{width:min(430px,calc(100vw - 48px))}.welcome button{width:100%}
</style>
