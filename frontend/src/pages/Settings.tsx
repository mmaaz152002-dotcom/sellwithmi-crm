import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { AiSettingsSection } from "../components/Ai";
import { ApiSettingsSection } from "../components/ApiSettings";
import NotificationSettings from "../components/NotificationSettings";
import SecuritySettings from "../components/SecuritySettings";
import EmailConnections from "../components/EmailConnections";
import AdminLogs from "../components/AdminLogs";
import { hasAdminRole } from "../lib/email";

const ROLES=["admin","manager","sales","team","finance","viewer"];
export default function Settings(){
  const qc=useQueryClient(); const {businessId,setBusinessId,me}=useAuth();
  const [params,setParams]=useSearchParams();
  const tabParam=params.get("tab");
  const tab = tabParam==="email" ? "email" : tabParam==="logs" ? "logs" : "general";
  const setTab=(t:string)=>setParams(t==="general"?{}:{tab:t});
  const [name,setName]=useState(""); const [email,setEmail]=useState(""); const [role,setRole]=useState("sales");
  const [msg,setMsg]=useState("");
  const {data:businesses=[]}=useQuery({queryKey:["businesses"],queryFn:api.businesses});
  // Logs live under All Businesses and are Owner/Admin only.
  const isAdmin = hasAdminRole(me?.memberships)
    || businesses.some(b=>b.role==="owner"||b.role==="admin");
  const showLogsTab = isAdmin && businessId==="all";
  const activeId = businessId!=="all" ? businessId : businesses[0]?.id;
  const active = businesses.find(b=>b.id===activeId);
  const {data:members=[]}=useQuery({queryKey:["members",activeId],queryFn:()=>api.members(activeId!),enabled:!!activeId});
  const {data:audit=[]}=useQuery({queryKey:["audit",activeId],queryFn:()=>api.audit(activeId!),enabled:!!activeId,retry:false});
  const create=useMutation({mutationFn:()=>api.createBusiness(name),onSuccess:()=>{setName("");qc.invalidateQueries({queryKey:["businesses"]});setMsg("Business created.");},onError:(e:any)=>setMsg(e.message)});
  const invite=useMutation({mutationFn:()=>api.invite(activeId!,email,role),onSuccess:()=>{setEmail("");qc.invalidateQueries({queryKey:["members",activeId]});setMsg("Invite sent (Mailpit locally) or existing user added.");},onError:(e:any)=>setMsg(e.message)});
  return <div className="space-y-4">
    <div><h1 className="text-[26px] font-semibold">Settings</h1><p className="text-sm text-[#555]">{tab==="email"
      ? "Email connections, identities and assignments for all businesses (Owner/Admin managed)."
      : tab==="logs"
        ? "Admin error and warning logs across all businesses (Owner/Admin only)."
        : "Businesses, team members, roles and audit log."}</p></div>
    <div className="flex gap-1 overflow-x-auto" role="tablist" aria-label="Settings sections">
      {[["general","General"],["email","Email / SMTP"],...(showLogsTab?[["logs","Logs"]]:[])].map(([id,label])=>
        <button key={id} role="tab" aria-selected={tab===id} onClick={()=>setTab(id)}
          className={`px-4 py-2 rounded-full text-sm font-semibold whitespace-nowrap ${tab===id?"bg-[#2E2E2E] text-white":"bg-white border border-[#E5E7EB]"}`}>{label}</button>)}
    </div>
    {tab==="email"
      ? <EmailConnections activeBusinessId={activeId} businesses={businesses} />
      : tab==="logs"
        ? (showLogsTab
            ? <AdminLogs businesses={businesses} />
            : <section className="card p-5">
                <h2 className="font-semibold">Logs</h2>
                <p className="mt-2 text-sm text-[#555]">{!isAdmin
                  ? "Admin logs are only available to Owners and Admins."
                  : "Admin logs cover every business, so they live under All Businesses. Switch to All Businesses to view them."}</p>
                <div className="mt-4 flex flex-wrap gap-2">
                  {isAdmin && <button className="btn-primary" onClick={()=>setBusinessId("all")}>Switch to All Businesses</button>}
                  <button className="btn-ghost" onClick={()=>setTab("general")}>Back to General</button>
                </div>
              </section>)
      : <>
    {msg&&<p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3">{msg}</p>}
    <div className="grid lg:grid-cols-2 gap-4">
      <section className="card p-5"><h2 className="font-semibold">Businesses</h2>
        <ul className="mt-3 space-y-2">{businesses.map(b=><li key={b.id} className="flex justify-between text-sm">
          <span className="font-medium">{b.name} <span className="text-[#777]">({b.slug} · {b.currency})</span></span>
          <span className="capitalize text-[#007A38] font-semibold">{b.role}</span></li>)}</ul>
        <form className="flex gap-2 mt-4" onSubmit={e=>{e.preventDefault();create.mutate();}}>
          <input className="input" placeholder="New business name" value={name} onChange={e=>setName(e.target.value)} required/>
          <button className="btn-primary shrink-0" disabled={create.isPending}>Add</button></form>
      </section>
      <section className="card p-5"><h2 className="font-semibold">Team — {active?.name||"—"}</h2>
        <ul className="mt-3 space-y-2">{members.map(m=><li key={m.membership_id} className="flex items-center justify-between gap-2 text-sm">
          <span><span className="font-medium">{m.name}</span> <span className="text-[#777]">{m.email}</span></span>
          <span className="flex items-center gap-2">
            <select className="border rounded-full px-2 py-1 capitalize" value={m.role}
              onChange={e=>api.patchRole(activeId!,m.membership_id,e.target.value).then(()=>qc.invalidateQueries({queryKey:["members",activeId]})).catch((x:any)=>setMsg(x.message))}>
              {["owner",...ROLES].map(r=><option key={r} value={r}>{r}</option>)}
            </select>
            <button className="text-[#DC2626] font-semibold" onClick={()=>api.removeMember(activeId!,m.membership_id).then(()=>qc.invalidateQueries({queryKey:["members",activeId]})).catch((x:any)=>setMsg(x.message))}>Remove</button>
          </span></li>)}</ul>
        <form className="flex flex-wrap gap-2 mt-4" onSubmit={e=>{e.preventDefault();invite.mutate();}}>
          <input className="input flex-1 min-w-[180px]" type="email" placeholder="teammate@email.com" value={email} onChange={e=>setEmail(e.target.value)} required/>
          <select className="border rounded-full px-3 capitalize" value={role} onChange={e=>setRole(e.target.value)}>
            {ROLES.map(r=><option key={r} value={r}>{r}</option>)}</select>
          <button className="btn-primary" disabled={invite.isPending}>Invite</button></form>
      </section>
    </div>
    <SecuritySettings />
    <NotificationSettings />
    <AiSettingsSection businessId={activeId} />
    <ApiSettingsSection businessId={activeId} businessName={active?.name} />
    <section className="card p-5"><h2 className="font-semibold">Audit log {active?`— ${active.name}`:""}</h2>
      {audit.length===0?<p className="text-sm text-[#777] mt-2">No audit entries visible (requires audit permission).</p>:
      <ul className="mt-3 space-y-1.5 text-sm">{audit.slice(0,20).map((a:any)=><li key={a.id} className="flex gap-3">
        <span className="text-[#777] tabular-nums">{new Date(a.created_at).toLocaleString()}</span><span className="font-medium">{a.action}</span><span className="text-[#777]">{a.entity_type}</span></li>)}</ul>}
    </section>
    </>}
  </div>;
}
