import { FormEvent, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

function Frame({title,sub,children}:{title:string;sub:string;children:any}){
  return <div className="min-h-screen grid place-items-center p-4">
    <div className="card w-full max-w-md p-7">
      <div className="text-2xl font-bold">SellWith<span className="text-[#00B14F]">MI</span> CRM</div>
      <h1 className="mt-5 text-[26px] font-semibold">{title}</h1><p className="text-sm text-[#555] mt-1">{sub}</p>
      <div className="mt-5">{children}</div>
    </div></div>;
}
function useSubmit(fn:()=>Promise<void>){
  const [err,setErr]=useState(""); const [busy,setBusy]=useState(false);
  const submit=async(e:FormEvent)=>{e.preventDefault();setBusy(true);setErr("");try{await fn();}catch(x:any){setErr(x.message);}finally{setBusy(false);}};
  return {err,busy,submit};
}
export function Login(){
  const [email,setEmail]=useState("");const [password,setPassword]=useState("");
  const [challenge,setChallenge]=useState("");const [code,setCode]=useState("");
  const {setMe}=useAuth();const nav=useNavigate();
  const {err,busy,submit}=useSubmit(async()=>{
    if(challenge){setMe(await api.verify2fa(challenge,code));nav("/");return;}
    const r=await api.login(email,password);
    if("requires_2fa" in r){setChallenge(r.challenge_token);return;}
    setMe(r);nav("/");});
  return <Frame title="Welcome back" sub="Log in to your agency workspace.">
    <form onSubmit={submit} className="space-y-4">
      <label className="block text-sm font-medium">Email<input className="input mt-1.5" type="email" required value={email} onChange={e=>setEmail(e.target.value)} autoComplete="email"/></label>
      {!challenge&&<label className="block text-sm font-medium">Password<input className="input mt-1.5" type="password" required value={password} onChange={e=>setPassword(e.target.value)} autoComplete="current-password"/></label>}
      {challenge&&<label className="block text-sm font-medium">Two-factor code<input className="input mt-1.5" required value={code} onChange={e=>setCode(e.target.value)} autoComplete="one-time-code" placeholder="123456 or recovery code"/></label>}
      {err&&<p className="text-sm text-[#DC2626]">{err}</p>}
      <button className="btn-primary w-full" disabled={busy}>{busy?"Logging in…":challenge?"Verify code":"Log in"}</button>
      <div className="flex justify-between text-sm"><Link className="text-[#007A38] font-semibold" to="/register">Create owner account</Link>
      <Link className="text-[#007A38] font-semibold" to="/forgot-password">Forgot password?</Link></div>
    </form></Frame>;
}
export function Register(){
  const [name,setName]=useState("");const [email,setEmail]=useState("");const [password,setPassword]=useState("");
  const {setMe}=useAuth();const nav=useNavigate();
  const {err,busy,submit}=useSubmit(async()=>{setMe(await api.register(name,email,password));nav("/");});
  return <Frame title="Create owner account" sub="First account only — creates Khutbif AI, Sellwithmi and Agency Services. Teammates join by invite.">
    <form onSubmit={submit} className="space-y-4">
      <label className="block text-sm font-medium">Name<input className="input mt-1.5" required value={name} onChange={e=>setName(e.target.value)}/></label>
      <label className="block text-sm font-medium">Email<input className="input mt-1.5" type="email" required value={email} onChange={e=>setEmail(e.target.value)}/></label>
      <label className="block text-sm font-medium">Password<input className="input mt-1.5" type="password" required minLength={8} value={password} onChange={e=>setPassword(e.target.value)}/></label>
      {err&&<p className="text-sm text-[#DC2626]">{err}</p>}
      <button className="btn-primary w-full" disabled={busy}>{busy?"Creating…":"Create account"}</button>
      <Link className="text-sm text-[#007A38] font-semibold" to="/login">Already have an account? Log in</Link>
    </form></Frame>;
}
export function Forgot(){
  const [email,setEmail]=useState("");const [done,setDone]=useState(false);
  const {err,busy,submit}=useSubmit(async()=>{await api.resetRequest(email);setDone(true);});
  return <Frame title="Reset password" sub="We will email you a reset link if the account exists.">
    {done?<p className="text-sm bg-[#E3FAF5] rounded-xl p-4">Check your inbox (Mailpit locally) for the reset link.</p>:
    <form onSubmit={submit} className="space-y-4">
      <label className="block text-sm font-medium">Email<input className="input mt-1.5" type="email" required value={email} onChange={e=>setEmail(e.target.value)}/></label>
      {err&&<p className="text-sm text-[#DC2626]">{err}</p>}
      <button className="btn-primary w-full" disabled={busy}>Send reset link</button>
    </form>}</Frame>;
}
export function Reset(){
  const [params]=useSearchParams();const [password,setPassword]=useState("");const nav=useNavigate();
  const {err,busy,submit}=useSubmit(async()=>{await api.resetConfirm(params.get("token")||"",password);nav("/login");});
  return <Frame title="Set new password" sub="Choose a new password for your account.">
    <form onSubmit={submit} className="space-y-4">
      <label className="block text-sm font-medium">New password<input className="input mt-1.5" type="password" required minLength={8} value={password} onChange={e=>setPassword(e.target.value)}/></label>
      {err&&<p className="text-sm text-[#DC2626]">{err}</p>}
      <button className="btn-primary w-full" disabled={busy}>Save password</button>
    </form></Frame>;
}
export function AcceptInvite(){
  const [params]=useSearchParams();const [name,setName]=useState("");const [password,setPassword]=useState("");
  const {setMe}=useAuth();const nav=useNavigate();
  const {err,busy,submit}=useSubmit(async()=>{setMe(await api.acceptInvite(params.get("token")||"",name,password));nav("/");});
  return <Frame title="Accept invite" sub="Create your account to join the workspace.">
    <form onSubmit={submit} className="space-y-4">
      <label className="block text-sm font-medium">Name<input className="input mt-1.5" required value={name} onChange={e=>setName(e.target.value)}/></label>
      <label className="block text-sm font-medium">Password<input className="input mt-1.5" type="password" required minLength={8} value={password} onChange={e=>setPassword(e.target.value)}/></label>
      {err&&<p className="text-sm text-[#DC2626]">{err}</p>}
      <button className="btn-primary w-full" disabled={busy}>Join workspace</button>
    </form></Frame>;
}
