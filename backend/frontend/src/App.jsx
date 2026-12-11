import React, {useEffect, useMemo, useState} from 'react'
import {NavLink, Navigate, Route, Routes, useLocation, useNavigate} from 'react-router-dom'
import { Activity, BarChart3, BookOpen, ChevronLeft, ChevronRight, CircleDot, Code2, FileBarChart2, FolderGit2, GitBranch, History, Home, LogOut, Menu, Moon, Plus, Settings, Sparkles, Sun, X } from "lucide-react";
import {motion} from 'framer-motion'
import Dashboard from './pages/Dashboard'
import NewAnalysis from './pages/NewAnalysis'
import AnalysisWorkflow from './pages/AnalysisWorkflow'
import Results from './pages/Results'
import Testing from './pages/Testing'
import HistoryPage from './pages/History'
import Report from './pages/Report'
import SettingsPage from './pages/Settings'
import About from './pages/About'
import RefactorViewer from './pages/RefactorViewer'
import {useAuth} from './auth'

const nav=[['/','Dashboard',Home],['/new-analysis','New Analysis',Plus],['/history','Analysis History',History],['/reports','Code Reports',FileBarChart2],['/settings','Settings',Settings],['/about','About Project',BookOpen]]
function Layout({children}){
 const [collapsed,setCollapsed]=useState(false),[mobile,setMobile]=useState(false),[dark,setDark]=useState(()=>localStorage.getItem('rr-theme')!=='light')
 const location=useLocation(); const navigate=useNavigate(); const {user,loading:authLoading,login,logout}=useAuth()
 useEffect(()=>{document.documentElement.dataset.theme=dark?'dark':'light';localStorage.setItem('rr-theme',dark?'dark':'light')},[dark])
 const title=useMemo(()=>{const item=nav.find(([to])=>to===location.pathname); if(item) return item[1]; if(location.pathname.includes('/workflow')) return 'Analysis Workflow'; if(location.pathname.includes('/results')) return 'Code Analysis'; if(location.pathname.includes('/testing')) return 'Testing & Validation'; if(location.pathname.includes('/smells/')) return 'Refactor Viewer'; if(location.pathname.includes('/runs/')) return 'Run Details'; return 'RepoRefine'},[location.pathname])
 return <div className="app-shell">
  <aside className={`sidebar ${collapsed?'collapsed':''} ${mobile?'mobile-open':''}`}>
   <div className="brand"><div className="brand-mark"><Sparkles size={17}/></div><div><strong>RepoRefine</strong><span>Autonomous refactoring</span></div><button className="icon-btn sidebar-close" onClick={()=>setMobile(false)}><X size={18}/></button></div>
   <nav>{nav.map(([to,label,Icon])=><NavLink key={to} to={to} onClick={()=>setMobile(false)} className={({isActive})=>isActive?'active':''}><Icon size={18}/><span>{label}</span></NavLink>)}</nav>
   <div className="sidebar-bottom"><div className="status-dot"><span/> {!collapsed&&'API ready'}</div><button className="icon-btn" onClick={()=>setDark(v=>!v)} aria-label="Toggle theme">{dark?<Sun size={18}/>:<Moon size={18}/>}</button></div>
   <button className="collapse-btn" onClick={()=>setCollapsed(v=>!v)}>{collapsed?<ChevronRight size={18}/>:<ChevronLeft size={18}/>}</button>
  </aside>
  {mobile&&<div className="mobile-scrim" onClick={()=>setMobile(false)}/>} 
  <main className="main"><header className="topbar"><button className="mobile-menu icon-btn" onClick={()=>setMobile(true)}><Menu/></button><div className="crumb"><Code2 size={17}/><span>RepoRefine</span><span className="slash">/</span><span className="muted">{title}</span></div><div className="top-actions"><div className="live"><span/> Workspace ready</div>{user?<><button className="profile" onClick={()=>navigate('/settings')}>{user.avatar_url?<img src={user.avatar_url} alt="" width={24} height={24} style={{borderRadius:'50%'}}/>:<span>{(user.username||'RR').slice(0,2).toUpperCase()}</span>}<b>{user.name||user.username}</b></button><button className="btn" onClick={logout}><LogOut size={14}/> Sign out</button></>:<button className="btn primary" disabled={authLoading} onClick={()=>login().catch(e=>alert(e.message))}><GitBranch size={14}/> Sign in with GitHub</button>}</div></header>{children}</main>
 </div>
}
export default function App(){return <Layout><Routes><Route path="/" element={<Dashboard/>}/><Route path="/new-analysis" element={<NewAnalysis/>}/><Route path="/analysis/:id/workflow" element={<AnalysisWorkflow/>}/><Route path="/analysis/:id/results" element={<Results/>}/><Route path="/analysis/:id/testing" element={<Testing/>}/><Route path="/history" element={<HistoryPage/>}/><Route path="/reports" element={<Report/>}/><Route path="/reports/:id" element={<Report/>}/><Route path="/settings" element={<SettingsPage/>}/><Route path="/about" element={<About/>}/><Route path="/runs/:id" element={<Results/>}/><Route path="/runs/:id/smells/:smellId" element={<RefactorViewer/>}/><Route path="/runs/:id/report" element={<Report/>}/><Route path="*" element={<Navigate to="/" replace/>}/></Routes></Layout>}
