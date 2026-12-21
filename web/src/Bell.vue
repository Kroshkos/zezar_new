<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import Ic from "./Icon.vue";
type Row = Record<string, any>;
const { api } = defineProps<{
  api: (p: string, m?: string, b?: unknown) => Promise<any>;
}>();
const names: Row = {
  assigned: "Назначение",
  dependent_deadline_shifted: "Сдвиг срока",
  edit_conflict: "Конфликт правок",
  mentioned: "Упоминание",
  status_changed: "Статус и прогресс",
  invite_or_role_changed: "Приглашения и роли",
  workspace_archived: "Пространство в архиве",
  card_stage_changed: "Стадия карточки",
  card_overdue: "Просрочка",
  report_submitted: "Отчёт сдан",
  acceptance_pending: "Ожидается приёмка",
  accepted: "Результат принят",
  rejected_rework: "Доработка",
  plan_blocked: "Блокировка",
  plan_unblocked: "Разблокировка",
  dilts_assigned: "Назначен опрос",
  dilts_submitted: "Опрос пройден",
  dilts_deadline_missed: "Пропущен срок",
  dilts_rerun: "Повтор опроса",
};
const count = ref(0),
  rows = ref<Row[]>([]),
  prefs = ref<Row>(),
  error = ref(""),
  ticket = ref<{code:string;url:string;bot_username:string;expires_at:number}>(),
  remaining = ref(0),
  busy = ref(false),
  feedback = ref(""),
  codeInput = ref<HTMLInputElement>(),
  opened = ref(false),
  offset = ref(0),
  total = ref(0),
  saved = ref("");
let timer: number, clock: number;
let checking = false;
function clearTicket() {
  ticket.value = undefined;
  remaining.value = 0;
  window.clearInterval(clock);
}
async function checkLink() {
  const active = ticket.value;
  if (!active || checking) return;
  checking = true;
  try {
    const status = await api("me/notifications");
    if (ticket.value===active && status.telegram_linked && prefs.value) {
      prefs.value.telegram_linked = true;
      clearTicket();
      feedback.value = "Telegram подключён. Выберите категории и сохраните настройки.";
    }
  } catch {
    if (active===ticket.value) feedback.value="Не удалось проверить подключение. Повторите проверку.";
  } finally { checking=false; }
}
async function issueCode() {
  if (busy.value) return;
  busy.value=true;
  feedback.value="";
  await run(async()=>{
    clearTicket();
    ticket.value = await api("me/telegram/link-token","POST");
    const tick = ()=>{
      if (!ticket.value) return;
      remaining.value=Math.max(0,ticket.value.expires_at-Math.floor(Date.now()/1000));
      if (!remaining.value) {
        clearTicket();
        feedback.value="Срок кода истёк. Обновите статус или получите новый код.";
      } else if (remaining.value%4===0 && !document.hidden) void checkLink();
    };
    clock=window.setInterval(tick,1000);
    tick();
  });
  busy.value=false;
}
async function copyCode(){
  const active=ticket.value;
  if (!active) return;
  try{
    await navigator.clipboard.writeText(active.code);
    if(active===ticket.value)feedback.value="Код скопирован";
  }catch{
    codeInput.value?.select();
    feedback.value="Скопируйте выделенный код вручную.";
  }
}
async function disconnect(){
  if (busy.value || !confirm("Отключить Telegram для аккаунта во всех организациях?")) return;
  busy.value=true;
  await run(async()=>{
    await api("me/telegram","DELETE");
    clearTicket();
    if (prefs.value) prefs.value.telegram_linked=false;
    feedback.value="Telegram отключён.";
  });
  busy.value=false;
}
async function run(fn: () => Promise<void>) {
  error.value = "";
  saved.value = "";
  try {
    await fn();
  } catch (e: any) {
    error.value = e.message;
  }
}
async function refresh() {
  count.value = (await api("notifications/unread-count")).count;
}
async function list() {
  const r = await api("notifications?limit=10&offset=" + offset.value);
  rows.value = r.items;
  total.value = r.total;
  await refresh();
}
const trigger=ref<HTMLButtonElement>()
function dismiss(){opened.value=false; trigger.value?.focus()}
function toggle() {
  opened.value = !opened.value;
  if (opened.value)
    run(async () => {
      prefs.value = await api("me/notifications");
      if (prefs.value?.telegram_linked) clearTicket();
      await list();
    });
}
function read(ids: string[]) {
  run(async () => {
    await api("notifications/read", "POST", { ids });
    await list();
  });
}
onMounted(() => {
  run(refresh);
  timer = window.setInterval(() => {
    if (!document.hidden) refresh().catch(() => {});
  }, 15000);
});
onUnmounted(() => {clearInterval(timer);clearTicket()});
</script>
<template>
  <div class="bell" @keydown.esc.stop="dismiss">
    <button ref="trigger" @click="toggle" :aria-expanded="opened">
      <Ic n="bell"/> Уведомления · <span aria-live="polite">{{ count }}</span>
    </button>
    <section v-if="opened">
      <div class="between"><h2>Уведомления</h2><button class="link" @click="dismiss">Закрыть</button></div>
      <p role="alert" v-if="error">{{ error }}</p>
      <button @click="run(list)">Обновить</button>
      <button
        v-if="rows.some((x) => !x.read_at)"
        @click="read(rows.map((x) => x.id))"
      >
        Прочитать на странице
      </button>
      <p v-if="!rows.length">Уведомлений пока нет</p>
      <div class="line" v-for="n in rows" :key="n.id">
        <span
          >{{ n.reminder_hours ? "Напоминание о Дилтсе ("+n.reminder_hours+" ч)" : names[n.event_type] }} ·
          {{ new Date(n.created / 1e6).toLocaleString("ru") }}</span
        >
        <a
          v-if="n.plan_id"
          :href="'/?workspace=' + n.workspace_id + '&plan=' + n.plan_id"
          >Открыть план</a
        >
        <button v-if="!n.read_at" @click="read([n.id])">Прочитано</button>
      </div>
      <button
        v-if="offset"
        @click="
          offset -= 10;
          run(list);
        "
      >
        Назад
      </button>
      <button
        v-if="offset + 10 < total"
        @click="
          offset += 10;
          run(list);
        "
      >
        Далее
      </button>
      <details v-if="prefs">
        <summary>Каналы и Telegram</summary>
        <div class="telegram">
          <div class="line"><b>{{prefs.telegram_linked?'Telegram подключён':'Telegram не подключён'}}</b>
            <button v-if="prefs.telegram_linked" :disabled="busy" @click="disconnect">Отключить Telegram</button>
            <button v-else class="primary" :disabled="busy" @click="issueCode">{{ticket?'Получить новый код':'Подключить Telegram'}}</button>
          </div>
          <template v-if="ticket && !prefs.telegram_linked">
            <p>Отправьте этот код одним сообщением в личный чат <b>@{{ticket.bot_username}}</b>. Кто первым активирует код, тот подключит свой чат к вашему аккаунту. Не пересылайте код или ссылку.</p>
            <input ref="codeInput" aria-label="Одноразовый код Telegram" readonly autocomplete="off" spellcheck="false" :value="ticket.code" @focus="codeInput?.select()"/>
            <div class="line">
              <button @click="copyCode">Скопировать код</button>
              <a :href="'https://t.me/'+ticket.bot_username" target="_blank" rel="noopener noreferrer">Открыть чат</a>
              <button @click="checkLink">Проверить привязку</button>
            </div>
            <p>Осталось {{Math.floor(remaining/60)}} мин {{remaining%60}} с. Новый код отменяет предыдущий.</p>
            <a :href="ticket.url" target="_blank" rel="noopener noreferrer">Подключить по одноразовой ссылке</a>
          </template>
          <p role="status">{{feedback}}</p>
          <p>Один личный чат для всего аккаунта. Уведомления выбираются отдельно для каждой организации.</p>
        </div>
        <div class="channels">
          <b>Событие</b><b>В приложении</b><b>Telegram</b>
          <template v-for="(cfg, key) in prefs.channels" :key="key"
            ><span>{{ names[key] }}</span>
            <label><span>В приложении</span><input
              type="checkbox"
              v-model="cfg.in_app"
              :aria-label="names[key] + ' в приложении'" /></label>
            <label><span>Telegram</span><input
              type="checkbox"
              v-model="cfg.telegram"
              :aria-label="names[key] + ' в Telegram'"
          /></label></template>
        </div>
        <button
          class="primary"
          @click="
            run(async () => {
              prefs = await api('me/notifications', 'PATCH', {
                version: prefs!.version,
                channels: prefs!.channels,
              });
              saved = 'Настройки сохранены';
            })
          "
        >
          Сохранить настройки
        </button>
        <p role="status">{{ saved }}</p>
      </details>
    </section>
  </div>
</template>
<style scoped>
.telegram{line-height:1.45;overflow-wrap:anywhere}.telegram input{width:100%;font:15px monospace}.telegram .line{padding:10px 0}.telegram a{margin:0}.telegram button:disabled{opacity:.55}
.bell {
  margin-bottom: 16px;
}
.line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.6rem;
  padding: 0.6rem 0;
  border-bottom: 1px solid #d2dcd6;
}
.line span {
  margin-right: auto;
}
.line a {
  margin: 0;
}
.channels {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 28% 25%;
  font-size: 14px;
  gap: 10px 4px;
  margin: 18px 0;
}
.channels input {
  height: 20px;
  accent-color: #125e4c;
}
.channels label{display:flex;justify-content:center;align-items:center}.channels label span{display:none}
@media(max-width:520px){
 .channels{grid-template-columns:1fr 1fr}
 .channels>b{display:none}
 .channels>span{grid-column:1/-1;font-weight:bold;padding-top:6px;border-top:1px solid #e0e5ef}
 .channels label{flex-wrap:wrap;justify-content:flex-start;font-size:13px;gap:3px}
 .channels label span{display:inline}
}
</style>
