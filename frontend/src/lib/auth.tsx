import { createContext, useContext, useEffect, useState, ReactNode } from "react";
import { api, Me } from "./api";
const Ctx = createContext<{me:Me|null;loading:boolean;setMe:(m:Me|null)=>void;businessId:string;setBusinessId:(id:string)=>void}>(
  {me:null,loading:true,setMe:()=>{},businessId:"all",setBusinessId:()=>{}});
export const useAuth = ()=>useContext(Ctx);
export function AuthProvider({children}:{children:ReactNode}){
  const [me,setMe]=useState<Me|null>(null); const [loading,setLoading]=useState(true);
  const [businessId,setBusinessIdState]=useState(localStorage.getItem("businessId")||"all");
  const setBusinessId=(id:string)=>{localStorage.setItem("businessId",id);setBusinessIdState(id);};
  useEffect(()=>{ api.me().then(setMe).catch(()=>api.refresh().then(setMe).catch(()=>setMe(null))).finally(()=>setLoading(false)); },[]);
  return <Ctx.Provider value={{me,loading,setMe,businessId,setBusinessId}}>{children}</Ctx.Provider>;
}
