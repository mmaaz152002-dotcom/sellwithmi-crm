import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";

type Biz = { id: string; name: string };
type UserRow = {
  id: string; name: string; email: string; is_active: boolean;
  role_key: string; role_name: string; business_access_all: boolean;
  business_ids: string[]; businesses: Biz[]; totp_enabled: boolean;
  must_change_password: boolean; last_login_at: string | null;
};
type RoleRow = {
  id: string; key: string; name: string; description: string;
  permissions: string[]; is_system: boolean; user_count: number;
};
type PermGroup = { group: string; permissions:
  { key: string; label: string; level: string }[] };

const LEVELS = ["view", "edit", "delete", "configure"] as const;
const LEVEL_LABEL: Record<string, string> = {
  view: "View", edit: "Create / Edit", delete: "Delete", configure: "Configure",
};

function useRoles() {
  return useQuery({
    queryKey: ["admin-roles"],
    queryFn: () => api.get<{ roles: RoleRow[]; permission_groups: PermGroup[] }>(
      "/api/v1/admin/roles"),
  });
}

export function UsersSettings() {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [msg, setMsg] = useState("");
  const [editing, setEditing] = useState<UserRow | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [access, setAccess] = useState<any>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ["admin-users", q],
    queryFn: () => api.get<{ users: UserRow[]; pending_invites: any[];
      businesses: Biz[] }>(`/api/v1/admin/users?q=${encodeURIComponent(q)}`),
  });
  const { data: rolesData } = useRoles();
  const roles = rolesData?.roles ?? [];
  const businesses = data?.businesses ?? [];
  const invalidate = () => qc.invalidateQueries({ queryKey: ["admin-users"] });
  const act = useMutation({
    mutationFn: (fn: () => Promise<any>) => fn(),
    onSuccess: (r: any) => {
      invalidate();
      setMsg(r?.temporary_password
        ? `Temporary password (shown once): ${r.temporary_password}`
        : "Done.");
    },
    onError: (e: any) => setMsg(e.message),
  });

  if (isLoading) return <section className="card p-5">Loading users…</section>;
  if (error) return <section className="card p-5 text-[#DC2626]">
    {(error as any).message}</section>;

  return <div className="space-y-4">
    {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3 break-all">{msg}</p>}
    <section className="card p-5">
      <div className="flex flex-wrap gap-2 items-center justify-between">
        <h2 className="font-semibold">Users</h2>
        <div className="flex gap-2">
          <input className="input" placeholder="Search name or email" value={q}
            onChange={(e) => setQ(e.target.value)} />
          <button className="btn-primary" onClick={() => setShowAdd(!showAdd)}>
            Add user</button>
        </div>
      </div>
      {showAdd && <AddUser roles={roles} businesses={businesses}
        onDone={(m: string) => { setShowAdd(false); setMsg(m); invalidate(); }}
        onError={setMsg} />}
      <div className="overflow-x-auto mt-4">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-[#777]">
            <th className="py-2">User</th><th>Role</th><th>Businesses</th>
            <th>2FA</th><th>Last login</th><th>Status</th><th></th></tr></thead>
          <tbody>{(data?.users ?? []).map((u) => <tr key={u.id}
            className="border-t border-[#EEF0F2]">
            <td className="py-2.5"><span className="font-medium">{u.name}</span>
              <span className="block text-[#777]">{u.email}</span></td>
            <td>{u.role_name}</td>
            <td>{u.business_access_all ? "All businesses"
              : u.businesses.map((b) => b.name).join(", ") || "—"}</td>
            <td>{u.totp_enabled ? "On" : "Off"}</td>
            <td>{u.last_login_at
              ? new Date(u.last_login_at).toLocaleString() : "Never"}</td>
            <td>{u.is_active ? "Active" : "Deactivated"}
              {u.must_change_password && " · must change password"}</td>
            <td className="text-right whitespace-nowrap">
              <button className="btn-ghost mr-1" onClick={() => setEditing(u)}>
                Edit</button>
              <button className="btn-ghost" onClick={() =>
                api.get(`/api/v1/admin/users/${u.id}/effective-access`)
                  .then(setAccess).catch((e: any) => setMsg(e.message))}>
                Access</button>
            </td></tr>)}
          </tbody>
        </table>
      </div>
      {editing && <EditUser user={editing} roles={roles} businesses={businesses}
        onClose={() => setEditing(null)}
        onSaved={() => { setEditing(null); invalidate(); setMsg("User saved."); }}
        onError={setMsg} act={act} />}
      {access && <section className="mt-4 border rounded-2xl p-4">
        <div className="flex justify-between">
          <h3 className="font-semibold">Effective access — {access.user.name}
            {" "}({access.user.role_name})</h3>
          <button className="btn-ghost" onClick={() => setAccess(null)}>Close</button>
        </div>
        <p className="text-sm text-[#555] mt-1">Businesses: {access.user.business_access_all
          ? "All" : access.user.businesses.map((b: Biz) => b.name).join(", ") || "none"}</p>
        <div className="grid md:grid-cols-2 gap-3 mt-3">
          {access.groups.map((g: any) => <div key={g.group}>
            <p className="font-medium text-sm">{g.group}</p>
            <ul className="text-sm">{g.permissions.map((p: any) =>
              <li key={p.key} className={p.granted ? "" : "text-[#AAA] line-through"}>
                {p.granted ? "✓" : "✕"} {p.label} ({LEVEL_LABEL[p.level]})</li>)}
            </ul></div>)}
        </div>
      </section>}
    </section>
    {(data?.pending_invites ?? []).length > 0 && <section className="card p-5">
      <h2 className="font-semibold">Pending invites</h2>
      <ul className="mt-3 space-y-2 text-sm">{data!.pending_invites.map((i: any) =>
        <li key={i.id} className="flex flex-wrap justify-between gap-2">
          <span>{i.email} · {i.role_key} · expires{" "}
            {new Date(i.expires_at).toLocaleDateString()}</span>
          <span className="flex gap-2">
            <button className="btn-ghost" onClick={() => act.mutate(() =>
              api.post(`/api/v1/admin/invites/${i.id}/resend`))}>Resend</button>
            <button className="text-[#DC2626] font-semibold" onClick={() =>
              act.mutate(() => api.del(`/api/v1/admin/invites/${i.id}`))}>
              Revoke</button>
          </span></li>)}
      </ul>
    </section>}
  </div>;
}

function BusinessAccess({ all, setAll, ids, setIds, businesses }: any) {
  return <div>
    <label className="flex items-center gap-2 text-sm font-medium">
      <input type="checkbox" checked={all}
        onChange={(e) => setAll(e.target.checked)} />
      Access to all businesses</label>
    {!all && <div className="mt-2 space-y-1">{businesses.map((b: Biz) =>
      <label key={b.id} className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={ids.includes(b.id)}
          onChange={(e) => setIds(e.target.checked
            ? [...ids, b.id] : ids.filter((x: string) => x !== b.id))} />
        {b.name}</label>)}
    </div>}
  </div>;
}

function AddUser({ roles, businesses, onDone, onError }: any) {
  const [form, setForm] = useState({ name: "", email: "", role_key: "viewer",
    mode: "invite", password: "" });
  const [all, setAll] = useState(true);
  const [ids, setIds] = useState<string[]>([]);
  const submit = (e: any) => {
    e.preventDefault();
    api.post<any>("/api/v1/admin/users", { ...form,
      password: form.password || null, business_access_all: all,
      business_ids: ids })
      .then((r) => onDone(r.invited ? "Invite sent."
        : r.temporary_password
          ? `User created. Temporary password (shown once): ${r.temporary_password}`
          : "User created."))
      .catch((err: any) => onError(err.message));
  };
  return <form onSubmit={submit} className="mt-4 border rounded-2xl p-4 space-y-3">
    <div className="grid md:grid-cols-2 gap-3">
      <input className="input" placeholder="Name" required value={form.name}
        onChange={(e) => setForm({ ...form, name: e.target.value })} />
      <input className="input" type="email" placeholder="Email" required
        value={form.email}
        onChange={(e) => setForm({ ...form, email: e.target.value })} />
      <select className="input" value={form.role_key} aria-label="Role"
        onChange={(e) => setForm({ ...form, role_key: e.target.value })}>
        {roles.map((r: RoleRow) => <option key={r.key} value={r.key}>{r.name}</option>)}
      </select>
      <select className="input" value={form.mode} aria-label="Create mode"
        onChange={(e) => setForm({ ...form, mode: e.target.value })}>
        <option value="invite">Send invite email</option>
        <option value="password">Create with temporary password</option>
      </select>
      {form.mode === "password" && <input className="input"
        placeholder="Temporary password (blank = generate)" value={form.password}
        onChange={(e) => setForm({ ...form, password: e.target.value })} />}
    </div>
    <BusinessAccess all={all} setAll={setAll} ids={ids} setIds={setIds}
      businesses={businesses} />
    <button className="btn-primary">Add user</button>
  </form>;
}

function EditUser({ user, roles, businesses, onClose, onSaved, onError, act }: any) {
  const [name, setName] = useState(user.name);
  const [email, setEmail] = useState(user.email);
  const [role, setRole] = useState(user.role_key);
  const [all, setAll] = useState(user.business_access_all);
  const [ids, setIds] = useState<string[]>(user.business_ids);
  const [tempPw, setTempPw] = useState("");
  const save = () => api.patch(`/api/v1/admin/users/${user.id}`, {
    name, email, role_key: role, business_access_all: all, business_ids: ids,
  }).then(onSaved).catch((e: any) => onError(e.message));
  return <section className="mt-4 border rounded-2xl p-4 space-y-3">
    <div className="flex justify-between">
      <h3 className="font-semibold">Edit {user.name}</h3>
      <button className="btn-ghost" onClick={onClose}>Close</button>
    </div>
    <div className="grid md:grid-cols-3 gap-3">
      <input className="input" value={name} aria-label="Name"
        onChange={(e) => setName(e.target.value)} />
      <input className="input" type="email" value={email} aria-label="Email"
        onChange={(e) => setEmail(e.target.value)} />
      <select className="input" value={role} aria-label="Role"
        onChange={(e) => setRole(e.target.value)}>
        {roles.map((r: RoleRow) => <option key={r.key} value={r.key}>{r.name}</option>)}
      </select>
    </div>
    <BusinessAccess all={all} setAll={setAll} ids={ids} setIds={setIds}
      businesses={businesses} />
    <div className="flex flex-wrap gap-2">
      <button className="btn-primary" onClick={save}>Save</button>
      <button className="btn-ghost" onClick={() => act.mutate(() =>
        api.post(`/api/v1/admin/users/${user.id}/send-password-recovery`))}>
        Send password recovery email</button>
      <button className="btn-ghost" onClick={() => act.mutate(() =>
        api.post(`/api/v1/admin/users/${user.id}/revoke-sessions`))}>
        Revoke sessions</button>
      {user.totp_enabled && <button className="btn-ghost" onClick={() =>
        act.mutate(() => api.post(`/api/v1/admin/users/${user.id}/2fa/reset`))}>
        Reset 2FA</button>}
      <button className="btn-ghost" onClick={() => act.mutate(() =>
        api.patch(`/api/v1/admin/users/${user.id}`,
          { is_active: !user.is_active }).then(() => { onClose(); }))}>
        {user.is_active ? "Deactivate" : "Reactivate"}</button>
    </div>
    <div className="flex flex-wrap gap-2">
      <input className="input flex-1 min-w-[220px]" value={tempPw}
        placeholder="Temporary password (blank = generate)"
        onChange={(e) => setTempPw(e.target.value)} />
      <button className="btn-ghost" onClick={() => act.mutate(() =>
        api.post(`/api/v1/admin/users/${user.id}/temporary-password`,
          { password: tempPw || null }))}>
        Set temporary password</button>
    </div>
    <p className="text-xs text-[#777]">Temporary password forces a password
      change on next login and revokes existing sessions.</p>
  </section>;
}

export function RolesSettings() {
  const qc = useQueryClient();
  const [msg, setMsg] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const { data, isLoading, error } = useRoles();
  const roles = data?.roles ?? [];
  const groups = data?.permission_groups ?? [];
  const role = roles.find((r) => r.key === selected) ?? roles[0];
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["admin-roles"] });
    qc.invalidateQueries({ queryKey: ["admin-users"] });
  };
  if (isLoading) return <section className="card p-5">Loading roles…</section>;
  if (error) return <section className="card p-5 text-[#DC2626]">
    {(error as any).message}</section>;
  return <div className="space-y-4">
    {msg && <p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">{msg}</p>}
    <section className="card p-5">
      <div className="flex flex-wrap justify-between gap-2">
        <h2 className="font-semibold">User Roles</h2>
        <div className="flex gap-2">
          <button className="btn-ghost" onClick={() => {
            const name = prompt("New role name (cloned from selected role)");
            if (!name || !role) return;
            api.post("/api/v1/admin/roles", { name, clone_from: role.key })
              .then(() => { invalidate(); setMsg("Role created."); })
              .catch((e: any) => setMsg(e.message));
          }}>Clone role</button>
          <button className="btn-primary" onClick={() => {
            const name = prompt("New role name");
            if (!name) return;
            api.post("/api/v1/admin/roles", { name, permissions: [] })
              .then(() => { invalidate(); setMsg("Role created."); })
              .catch((e: any) => setMsg(e.message));
          }}>New role</button>
        </div>
      </div>
      <div className="flex flex-wrap gap-2 mt-4">
        {roles.map((r) => <button key={r.key}
          onClick={() => setSelected(r.key)}
          className={`px-3 py-1.5 rounded-full text-sm font-semibold ${role?.key === r.key
            ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
          {r.name} <span className="opacity-60">({r.user_count})</span></button>)}
      </div>
      {role && <RoleEditor key={role.key} role={role} groups={groups}
        onSaved={() => { invalidate(); setMsg("Role saved."); }}
        onError={setMsg} onDeleted={() => {
          setSelected(null); invalidate(); setMsg("Role deleted."); }} />}
    </section>
  </div>;
}

function RoleEditor({ role, groups, onSaved, onError, onDeleted }: any) {
  const [name, setName] = useState(role.name);
  const [description, setDescription] = useState(role.description);
  const [perms, setPerms] = useState<string[]>(role.permissions);
  const toggle = (key: string, on: boolean) =>
    setPerms(on ? [...perms, key] : perms.filter((p) => p !== key));
  return <div className="mt-4 space-y-4">
    <div className="grid md:grid-cols-2 gap-3">
      <input className="input" value={name} aria-label="Role name"
        onChange={(e) => setName(e.target.value)} />
      <input className="input" value={description} aria-label="Description"
        placeholder="Description"
        onChange={(e) => setDescription(e.target.value)} />
    </div>
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead><tr className="text-left text-[#777]">
          <th className="py-2">Menu / area</th>
          {LEVELS.map((l) => <th key={l} className="text-center">
            {LEVEL_LABEL[l]}</th>)}
        </tr></thead>
        <tbody>
          {groups.map((g: PermGroup) => {
            const labels = [...new Set(g.permissions.map((p) => p.label))];
            return labels.map((label) => <tr key={g.group + label}
              className="border-t border-[#EEF0F2]">
              <td className="py-2"><span className="text-[#777]">{g.group} · </span>
                {label}</td>
              {LEVELS.map((level) => {
                const p = g.permissions.find(
                  (x) => x.label === label && x.level === level);
                return <td key={level} className="text-center">
                  {p ? <input type="checkbox" aria-label={`${label} ${level}`}
                    checked={perms.includes(p.key)}
                    onChange={(e) => toggle(p.key, e.target.checked)} />
                    : <span className="text-[#DDD]">—</span>}
                </td>;
              })}
            </tr>);
          })}
        </tbody>
      </table>
    </div>
    <div className="flex gap-2">
      <button className="btn-primary" onClick={() =>
        api.patch(`/api/v1/admin/roles/${role.id}`,
          { name, description, permissions: perms })
          .then(onSaved).catch((e: any) => onError(e.message))}>
        Save role</button>
      {!role.is_system && <button className="text-[#DC2626] font-semibold"
        onClick={() => api.del(`/api/v1/admin/roles/${role.id}`)
          .then(onDeleted).catch((e: any) => onError(e.message))}>
        Delete role</button>}
    </div>
  </div>;
}
