import { createContext, useContext, useEffect, useState, ReactNode } from "react";
import { api, Me, setAuthFailureHandler } from "./api";
const Ctx = createContext<{me:Me|null;loading:boolean;setMe:(m:Me|null)=>void;businessId:string;setBusinessId:(id:string)=>void}>(
  {me:null,loading:true,setMe:()=>{},businessId:"all",setBusinessId:()=>{}});
export const useAuth = ()=>useContext(Ctx);
export function AuthProvider({children}:{children:ReactNode}){
  const [me,setMe]=useState<Me|null>(null); const [loading,setLoading]=useState(true);
  const [businessId,setBusinessIdState]=useState(localStorage.getItem("businessId")||"all");
  const setBusinessId=(id:string)=>{localStorage.setItem("businessId",id);setBusinessIdState(id);};
  useEffect(()=>{
    /* A genuinely dead session mid-use (refresh rejected) clears `me`;
       Protected then redirects to /login. Transient failures don't. */
    setAuthFailureHandler(()=>setMe(null));
    let cancelled=false;
    /* api.me() already refreshes + retries once on an expired access
       token (single-flight in lib/api.ts), so bootstrap is one call.
       Protected renders a skeleton while loading, so no page queries
       fire before this resolves. */
    api.me()
      .then(m=>{ if(!cancelled) setMe(m); })
      .catch(()=>{ if(!cancelled) setMe(null); })
      .finally(()=>{ if(!cancelled) setLoading(false); });
    return ()=>{ cancelled=true; setAuthFailureHandler(null); };
  },[]);
  return <Ctx.Provider value={{me,loading,setMe,businessId,setBusinessId}}>{children}</Ctx.Provider>;
}
