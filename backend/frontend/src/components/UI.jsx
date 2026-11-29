import React from 'react'
import {AlertCircle, Check, CircleDot, Loader2, Minus, XCircle} from 'lucide-react'
export function StatusBadge({status='completed'}){const s=String(status).toLowerCase(); const Icon=s==='completed'||s==='passed'?Check:s==='failed'?XCircle:CircleDot; return <span className={`badge ${s}`}><span className="badge-dot"/><Icon size={11}/>{s.charAt(0).toUpperCase()+s.slice(1)}</span>}
export function SeverityBadge({severity='medium'}){return <span className={`severity ${String(severity).toLowerCase()}`}>{severity}</span>}
export function Loading({label='Loading data…'}){return <div className="loading"><Loader2 size={16} className="spin"/>{label}</div>}
export function ErrorState({message,onRetry}){return <div className="state-card error"><AlertCircle size={19}/><div><strong>Something went wrong</strong><p>{message}</p>{onRetry&&<button className="btn secondary" onClick={onRetry}>Retry</button>}</div></div>}
export function EmptyState({title='Nothing here yet',text='Start an analysis to see results.'}){return <div className="empty"><div className="empty-icon"><Minus size={20}/></div><h3>{title}</h3><p>{text}</p></div>}
export function PageHeader({eyebrow,title,description,actions}){return <div className="section-head page-section-head"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1>{description&&<p>{description}</p>}</div>{actions&&<div className="heading-actions">{actions}</div>}</div>}
