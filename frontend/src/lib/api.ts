export type Membership = { business_id:string; business_name:string; business_slug:string; role:string; color:string; currency:string };
export type Me = { user:{id:string;name:string;email:string;is_active:boolean}; memberships:Membership[] };
export type Business = { id:string;name:string;slug:string;color:string;currency:string;timezone:string;status:string;role:string };
export type Member = { membership_id:string;user_id:string;name:string;email:string;role:string };

async function req<T>(path:string, init:RequestInit={}):Promise<T>{
  const res = await fetch(path,{credentials:"include",headers:{"Content-Type":"application/json","X-Requested-With":"XMLHttpRequest",...(init.headers||{})},...init});
  const data = await res.json().catch(()=>({}));
  if(!res.ok){ const err = new Error(data?.error?.message || `Request failed (${res.status})`) as Error & {status:number};
    err.status = res.status; throw err; }
  return data as T;
}
export const api = {
  get:<T,>(path:string)=>req<T>(path),
  post:<T,>(path:string,body?:unknown)=>req<T>(path,{method:"POST",body:body===undefined?undefined:JSON.stringify(body)}),
  patch:<T,>(path:string,body:unknown)=>req<T>(path,{method:"PATCH",body:JSON.stringify(body)}),
  put:<T,>(path:string,body:unknown)=>req<T>(path,{method:"PUT",body:JSON.stringify(body)}),
  del:<T,>(path:string)=>req<T>(path,{method:"DELETE"}),
  upload:async<T,>(path:string,form:FormData):Promise<T>=>{
    const res=await fetch(path,{method:"POST",credentials:"include",headers:{"X-Requested-With":"XMLHttpRequest"},body:form});
    const data=await res.json().catch(()=>({}));
    if(!res.ok) throw new Error(data?.error?.message||`Request failed (${res.status})`);
    return data as T;
  },
  download:async(path:string,filename:string,body?:unknown)=>{
    const res=await fetch(path,{method:body?"POST":"GET",credentials:"include",
      headers:{"Content-Type":"application/json","X-Requested-With":"XMLHttpRequest"},
      body:body?JSON.stringify(body):undefined});
    if(!res.ok) throw new Error(`Download failed (${res.status})`);
    const url=URL.createObjectURL(await res.blob());
    const a=document.createElement("a"); a.href=url; a.download=filename; a.click(); URL.revokeObjectURL(url);
  },
  me:()=>req<Me>("/api/v1/auth/me"),
  login:(email:string,password:string)=>req<Me|{requires_2fa:true;challenge_token:string}>("/api/v1/auth/login",{method:"POST",body:JSON.stringify({email,password})}),
  verify2fa:(challenge_token:string,code:string)=>req<Me>("/api/v1/auth/2fa/verify",{method:"POST",body:JSON.stringify({challenge_token,code})}),
  register:(name:string,email:string,password:string)=>req<Me>("/api/v1/auth/register",{method:"POST",body:JSON.stringify({name,email,password})}),
  logout:()=>req("/api/v1/auth/logout",{method:"POST"}),
  refresh:()=>req<Me>("/api/v1/auth/refresh",{method:"POST"}),
  resetRequest:(email:string)=>req("/api/v1/auth/password-reset/request",{method:"POST",body:JSON.stringify({email})}),
  resetConfirm:(token:string,password:string)=>req("/api/v1/auth/password-reset/confirm",{method:"POST",body:JSON.stringify({token,password})}),
  acceptInvite:(token:string,name:string,password:string)=>req<Me>("/api/v1/auth/invite/accept",{method:"POST",body:JSON.stringify({token,name,password})}),
  businesses:()=>req<Business[]>("/api/v1/businesses"),
  createBusiness:(name:string)=>req<Business>("/api/v1/businesses",{method:"POST",body:JSON.stringify({name})}),
  members:(id:string)=>req<Member[]>(`/api/v1/businesses/${id}/members`),
  invite:(id:string,email:string,role:string)=>req(`/api/v1/businesses/${id}/invites`,{method:"POST",body:JSON.stringify({email,role})}),
  patchRole:(id:string,mid:string,role:string)=>req<Member>(`/api/v1/businesses/${id}/members/${mid}`,{method:"PATCH",body:JSON.stringify({role})}),
  removeMember:(id:string,mid:string)=>req(`/api/v1/businesses/${id}/members/${mid}`,{method:"DELETE"}),
  audit:(id:string)=>req<any[]>(`/api/v1/businesses/${id}/audit-logs`),
};
