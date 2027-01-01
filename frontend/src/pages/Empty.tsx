export default function Empty({title,phase}:{title:string;phase:string}){
  return <div className="card p-8 text-center">
    <h1 className="text-[26px] font-semibold">{title}</h1>
    <p className="text-sm text-[#555] mt-2">This module is built in {phase}. The foundation (auth, businesses, roles) is ready for it.</p>
  </div>;
}
