export type Membership = { business_id:string; business_name:string; business_slug:string; role:string; color:string; currency:string; permissions?:string[] };
export type Me = { user:{id:string;name:string;email:string;is_active:boolean;role_key?:string;business_access_all?:boolean;must_change_password?:boolean;permissions?:string[]}; memberships:Membership[] };
export type Business = { id:string;name:string;slug:string;color:string;currency:string;timezone:string;status:string;role:string };
export type Member = { membership_id:string;user_id:string;name:string;email:string;role:string };

export type ApiError = Error & { status:number; data:unknown };
/** Server-pagination envelope for collection endpoints (page/page_size
 * 25|50|100): {items,total,page,page_size}. */
export type Paginated<T> = { items:T[]; total:number; page:number; page_size:number };
const asRecord = (v:unknown):Record<string,unknown>|null =>
  v && typeof v==="object" && !Array.isArray(v) ? v as Record<string,unknown> : null;
function apiError(status:number, data:unknown):ApiError{
  const root = asRecord(data);
  const detail = asRecord(root?.detail);
  const message =
    (typeof asRecord(root?.error)?.message==="string" && asRecord(root?.error)?.message as string)
    || (typeof detail?.message==="string" && detail.message)
    || (typeof root?.detail==="string" && root.detail)
    || (typeof root?.message==="string" && root.message)
    || `Request failed (${status})`;
  const err = new Error(message) as ApiError;
  err.status = status; err.data = data; return err;
}
/* ---- Access-token refresh (single-flight) ----
 * Access tokens live 30 minutes; the refresh cookie lives 7 days. Any
 * request that fails with 401 "Not authenticated" (the exact detail from
 * backend deps.current_user) transparently refreshes once and retries the
 * original request once, so an expired access token never surfaces as an
 * error mid-session. Other 401s (wrong password, bad 2FA code, webhook
 * secret) are real failures and are never retried. Parallel requests all
 * await the same in-flight refresh instead of racing rotations. */
let refreshInFlight:Promise<Me>|null = null;
let lastRefreshOkAt = 0;
let onAuthFailure:(()=>void)|null = null;
/** AuthProvider registers this so a genuinely dead session (refresh
 * rejected, or still unauthenticated after refresh) drops `me` and the
 * router sends the user to /login. Transient refresh failures (network,
 * 5xx) do not call it. */
export function setAuthFailureHandler(fn:(()=>void)|null){ onAuthFailure = fn; }

export function refreshSession():Promise<Me>{
  if(!refreshInFlight){
    refreshInFlight = (async()=>{
      const res = await fetch("/api/v1/auth/refresh",{method:"POST",credentials:"include",
        headers:{"Content-Type":"application/json","X-Requested-With":"XMLHttpRequest"}});
      const data:unknown = await res.json().catch(()=>({}));
      if(!res.ok) throw apiError(res.status, data);
      lastRefreshOkAt = Date.now();
      return data as Me;
    })().finally(()=>{ refreshInFlight = null; });
  }
  return refreshInFlight;
}

/* Credential endpoints: a 401 here means the credentials were wrong, not
 * that the access token expired. Never refresh/retry these. */
const NO_REFRESH_PATHS = ["/api/v1/auth/login","/api/v1/auth/register",
  "/api/v1/auth/2fa/verify","/api/v1/auth/refresh","/api/v1/auth/invite/accept"];
const noRefresh = (path:string)=>{
  const p = path.split("?")[0];
  return NO_REFRESH_PATHS.includes(p) || p.startsWith("/api/v1/auth/password-reset/");
};

async function isNotAuthenticated(res:Response):Promise<boolean>{
  if(res.status!==401) return false;
  const data:unknown = await res.clone().json().catch(()=>null);
  const root = asRecord(data);
  const message = (typeof asRecord(root?.error)?.message==="string" && asRecord(root?.error)?.message)
    || (typeof root?.detail==="string" && root.detail);
  return message==="Not authenticated";
}

async function fetchWithRefresh(path:string, init:RequestInit, retried=false):Promise<Response>{
  const startedAt = Date.now();
  const {headers, ...rest} = init;
  const isForm = typeof FormData!=="undefined" && init.body instanceof FormData;
  const res = await fetch(path,{credentials:"include",...rest,
    headers:{...(isForm?{}:{"Content-Type":"application/json"}),
      "X-Requested-With":"XMLHttpRequest",...(headers||{})}});
  if(noRefresh(path) || !(await isNotAuthenticated(res))) return res;
  if(retried){
    /* Refreshed and still unauthenticated: the session is really gone. */
    onAuthFailure?.();
    return res;
  }
  if(lastRefreshOkAt > startedAt){
    /* This request was sent with the old cookie while another request's
     * refresh was already completing; the jar now holds a fresh token,
     * so just retry — do not rotate again. */
    return fetchWithRefresh(path, init, true);
  }
  try{
    await refreshSession();
  }catch(err){
    /* Only a rejected refresh token ends the session. Network/5xx is
     * transient: surface the original 401 and keep the user signed in. */
    if((err as ApiError)?.status===401) onAuthFailure?.();
    return res;
  }
  return fetchWithRefresh(path, init, true);
}

async function req<T>(path:string, init:RequestInit={}):Promise<T>{
  const res = await fetchWithRefresh(path, init);
  const data:unknown = await res.json().catch(()=>({}));
  if(!res.ok) throw apiError(res.status, data);
  return data as T;
}
export const api = {
  get:<T,>(path:string)=>req<T>(path),
  post:<T,>(path:string,body?:unknown)=>req<T>(path,{method:"POST",body:body===undefined?undefined:JSON.stringify(body)}),
  patch:<T,>(path:string,body:unknown)=>req<T>(path,{method:"PATCH",body:JSON.stringify(body)}),
  put:<T,>(path:string,body:unknown)=>req<T>(path,{method:"PUT",body:JSON.stringify(body)}),
  del:<T,>(path:string)=>req<T>(path,{method:"DELETE"}),
  upload:async<T,>(path:string,form:FormData):Promise<T>=>{
    const res=await fetchWithRefresh(path,{method:"POST",body:form});
    const data:unknown=await res.json().catch(()=>({}));
    if(!res.ok) throw apiError(res.status, data);
    return data as T;
  },
  download:async(path:string,filename:string,body?:unknown)=>{
    const res=await fetchWithRefresh(path,{method:body?"POST":"GET",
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
  refresh:()=>refreshSession(),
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
  changePassword:(current_password:string,new_password:string)=>req("/api/v1/auth/change-password",{method:"POST",body:JSON.stringify({current_password,new_password})}),
};
