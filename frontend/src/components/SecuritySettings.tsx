import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";

export default function SecuritySettings(){
  const qc=useQueryClient();
  const [password,setPassword]=useState(""); const [code,setCode]=useState("");
  const [secret,setSecret]=useState(""); const [uri,setUri]=useState("");
  const [recovery,setRecovery]=useState<string[]>([]); const [msg,setMsg]=useState("");
  const {data:status}=useQuery({queryKey:["2fa-status"],queryFn:()=>api.get<any>("/api/v1/auth/2fa/status")});
  const {data:sessions=[]}=useQuery({queryKey:["sessions"],queryFn:()=>api.get<any[]>("/api/v1/auth/sessions")});
  const run=async(fn:()=>Promise<any>,ok:string)=>{try{const r=await fn();setMsg(ok);
    qc.invalidateQueries({queryKey:["2fa-status"]});qc.invalidateQueries({queryKey:["sessions"]});return r;}
    catch(e:any){setMsg(e.message);}};
  return <section className="card p-5">
    <h2 className="font-semibold">Security — two-factor & sessions</h2>
    <p className="text-sm text-[#555] mt-1">2FA is {status?.enabled?`on (${status.recovery_codes_remaining} recovery codes left)`:"off"}.
      Use any authenticator app (Google/Microsoft Authenticator, 1Password…).</p>
    {msg&&<p className="text-sm bg-[#E3FAF5] rounded-xl px-4 py-3 mt-3">{msg}</p>}
    <div className="flex flex-wrap gap-2 mt-4">
      <input className="input flex-1 min-w-[180px]" type="password" placeholder="Your password" value={password}
        onChange={e=>setPassword(e.target.value)} autoComplete="current-password"/>
      <input className="input w-44" placeholder="6-digit code" value={code} onChange={e=>setCode(e.target.value)}/>
      {!status?.enabled&&!secret&&<button className="btn-primary" onClick={async()=>{
        const r=await run(()=>api.post<any>("/api/v1/auth/2fa/setup",{password}),"Scan the secret in your authenticator, then enter a code and Enable.");
        if(r){setSecret(r.secret);setUri(r.otpauth_uri);}}}>Set up 2FA</button>}
      {!status?.enabled&&secret&&<button className="btn-primary" onClick={async()=>{
        const r=await run(()=>api.post<any>("/api/v1/auth/2fa/enable",{password,code}),"2FA enabled. Save your recovery codes now — shown once.");
        if(r){setRecovery(r.recovery_codes);setSecret("");}}}>Enable 2FA</button>}
      {status?.enabled&&<button className="btn-ghost text-[#DC2626]" onClick={()=>
        run(()=>api.post("/api/v1/auth/2fa/disable",{password,code}),"2FA disabled.")}>Disable 2FA</button>}
    </div>
    {secret&&<div className="text-sm mt-3 space-y-1"><p>Secret key: <code className="font-mono break-all">{secret}</code></p>
      <p className="break-all text-[#555]">{uri}</p></div>}
    {recovery.length>0&&<div className="text-sm mt-3"><p className="font-medium">Recovery codes (save somewhere safe):</p>
      <ul className="font-mono mt-1">{recovery.map(c=><li key={c}>{c}</li>)}</ul></div>}
    <h3 className="font-medium mt-6">Active sessions</h3>
    <ul className="mt-2 space-y-2 text-sm">{sessions.map((s:any)=><li key={s.id} className="flex flex-wrap items-center justify-between gap-2">
      <span>{s.current?"This device · ":""}{s.user_agent||"Unknown device"} <span className="text-[#777]">{s.ip_address||""} · since {new Date(s.created_at).toLocaleString()}</span></span>
      {!s.current&&<button className="text-[#DC2626] font-semibold" onClick={()=>
        run(()=>api.del(`/api/v1/auth/sessions/${s.id}`),"Session revoked.")}>Revoke</button>}
    </li>)}</ul>
    {sessions.length>1&&<button className="btn-ghost mt-3" onClick={()=>
      run(()=>api.post("/api/v1/auth/sessions/revoke-others"),"Other sessions revoked.")}>Revoke all other sessions</button>}
  </section>;
}
