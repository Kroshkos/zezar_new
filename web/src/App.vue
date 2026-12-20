<script setup lang="ts">
import { computed, ref, onMounted } from "vue";
import Operations from "./Operations.vue";
import AcceptanceQueue from "./AcceptanceQueue.vue";
import Bell from "./Bell.vue";
import Planner from "./Planner.vue";
const opened = ref<Space>();
const initial = ref("");
const initialTab=ref("");
type User = {
  id: string;
  display_name: string;
  operator: boolean;
  impersonating: boolean;
  tenant_id: string | null;
  csrf_token: string;
};
type Org = {
  id: string;
  name: string;
  org_role: string;
  quota_workspaces: number;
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
  spaces.value = [];
  pending.value = [];
  inviteLink.value = "";
  user.value = await api("me");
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
    spaces.value = await all("workspaces");
    if (incoming.has("workspace")) {
      sessionStorage.removeItem("destination");
      const match = spaces.value.find(
        (x) => x.id === incoming.get("workspace"),
      );
      if (match) {
        opened.value = match;
        initial.value = incoming.get("plan") || "";
      }
      history.replaceState(null, "", "/");
    }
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
  <header>
    <strong>Цезарь</strong><span v-if="user">{{ user.display_name }}</span>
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
          await api('auth/logout', 'POST');
          goHome();
        })
      "
    >
      Выйти
    </button>
  </header>
  <main>
    <p v-if="banner" role="status">{{ banner }}</p>
    <Bell
      v-if="user?.tenant_id && !user.impersonating"
      :key="user.tenant_id"
      :api="api"
    />
    <p aria-live="polite">{{ error }}</p>
    <p v-if="!ready">Загрузка…</p>
    <section v-else-if="!user" class="welcome">
      <small>ПРОЕКТНОЕ ПЛАНИРОВАНИЕ</small>
      <h1>Вход в Цезарь</h1>
      <p>Войдите с Яндекс ID, чтобы открыть пространства вашей команды.</p>
      <a :href="login">Войти через Яндекс</a>
    </section>
    <Planner
      v-else-if="opened"
      :workspace="opened"
      :initial="initial"
      :initial-tab="initialTab"
      :api="api"
      :readonly="user.impersonating"
      @close="
        opened = undefined;
        initial = '';
        initialTab = '';
        run(load);
      "
    />
    <template v-else>
      <h1>Пространства</h1>
      <Operations
        v-if="admin"
        :key="user.tenant_id || 'platform'"
        :api="api"
        :operator="user.operator"
      />
      <AcceptanceQueue v-if="org?.org_role==='org_admin'" :api="api" @open="(wid,pid)=>{opened=spaces.find(x=>x.id===wid);initial=pid;initialTab='Канбан'}"/>
      <div v-if="admin && org">
        <a href="/api/v1/orgs/current/export" download
          >Экспорт организации JSON</a
        >
        <a href="/api/v1/orgs/current/export?format=xlsx" download>XLSX</a>
      </div>
      <label
        >Организация
        <select
          :value="user.tenant_id || ''"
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
            (admin || org.org_role === 'org_manager') && !user.impersonating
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
        <p v-if="!spaces.length">
          В этой организации пока нет доступных пространств.
        </p>
        <p v-if="inviteLink" role="status">
          Одноразовая ссылка <code>{{ inviteLink }}</code>
        </p>
        <article v-for="w in spaces" :key="w.id">
          <small
            >{{ types[w.type] }} ·
            {{ w.status === "active" ? "Активно" : "В архиве" }}</small
          >
          <h2>{{ w.name }}</h2>
          <button class="primary" @click="opened = w">Открыть планы</button>
          <template v-if="!user.impersonating">
            <button
              v-if="admin"
              @click="
                mutate(
                  'workspaces/' +
                    w.id +
                    (w.status === 'active' ? '/archive' : '/restore'),
                  { version: w.version },
                )
              "
            >
              {{ w.status === "active" ? "В архив" : "Восстановить" }}
            </button>
            <details
              v-if="
                w.permissions.includes('members:write') &&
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
        </article>
      </template>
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
  </main>
</template>
