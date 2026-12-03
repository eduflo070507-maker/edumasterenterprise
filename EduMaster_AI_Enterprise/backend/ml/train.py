from __future__ import annotations
import argparse, json, random, sys, os
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import connect, uid, now_iso

TABULAR_FEATURES=['active_days_14d','sessions_14d','completion_ratio','assessment_mean','assessment_trend','late_submissions_30d','content_engagement','skill_evidence_score','days_since_last_activity']
SEQUENCE_FEATURES=[f'seq_{step}_{field}' for step in range(1,6) for field in ('event_code','duration_norm','days_ago_norm')]
TARGETS=['target_completion_30d','target_mastery_level','target_dropout_risk','target_recommendation']

class MultiTaskNet(nn.Module):
    """Rama tabular + GRU temporal + fusión compartida + cuatro cabezas."""
    def __init__(self,input_features:int,sequence_features:int=3,hidden:int=32):
        super().__init__()
        self.tabular=nn.Sequential(nn.Linear(input_features,64),nn.ReLU(),nn.Dropout(.18),nn.Linear(64,32),nn.ReLU())
        self.temporal=nn.GRU(input_size=sequence_features,hidden_size=16,batch_first=True)
        self.fusion=nn.Sequential(nn.Linear(48,32),nn.LayerNorm(32),nn.ReLU(),nn.Dropout(.15))
        self.completion=nn.Linear(32,1)
        self.mastery=nn.Linear(32,5)
        self.dropout=nn.Linear(32,1)
        self.recommendation=nn.Linear(32,4)
    def forward(self,x,seq):
        tab=self.tabular(x)
        _,h=self.temporal(seq)
        z=self.fusion(torch.cat([tab,h[-1]],dim=1))
        return {'completion':self.completion(z).squeeze(-1),'mastery':self.mastery(z),'dropout':self.dropout(z).squeeze(-1),'recommendation':self.recommendation(z)}

def set_run(run_id, **values):
    conn=connect()
    try:
        sets=','.join(f'{k}=?' for k in values)
        conn.execute(f'UPDATE model_runs SET {sets} WHERE id=?',(*values.values(),run_id));conn.commit()
    finally:conn.close()

def train(csv_path:str,run_id:str,org_id:str,dataset_id:str,max_epochs=60):
    torch.manual_seed(42);np.random.seed(42);random.seed(42);torch.set_num_threads(1)
    df=pd.read_csv(csv_path)
    if len(df)<8:raise ValueError('Se requieren al menos 8 estudiantes con evidencias para entrenar y separar entrenamiento, validación y prueba.')
    for col in TABULAR_FEATURES+SEQUENCE_FEATURES+TARGETS:
        if col not in df.columns:raise ValueError(f'Falta columna requerida: {col}. Construye una nueva versión del dataset.')
    x=df[TABULAR_FEATURES].replace([np.inf,-np.inf],np.nan).fillna(0).astype('float32').to_numpy()
    seq=df[SEQUENCE_FEATURES].replace([np.inf,-np.inf],np.nan).fillna(0).astype('float32').to_numpy().reshape(len(df),5,3)
    yc=df['target_completion_30d'].astype('float32').to_numpy()
    ym=df['target_mastery_level'].astype('int64').clip(0,4).to_numpy()
    yd=df['target_dropout_risk'].astype('float32').to_numpy()
    yr=df['target_recommendation'].astype('int64').clip(0,3).to_numpy()
    if not np.isfinite(x).all() or not np.isfinite(seq).all():raise ValueError('El dataset contiene valores no numéricos o infinitos en las variables de entrada.')
    if not np.isfinite(yc).all() or not np.isfinite(yd).all():raise ValueError('Las etiquetas de finalización y riesgo deben ser numéricas y no nulas.')
    if not set(np.unique(yc)).issubset({0.0,1.0}) or not set(np.unique(yd)).issubset({0.0,1.0}):raise ValueError('Las etiquetas de finalización y riesgo deben usar 0 o 1.')
    if np.any((ym<0)|(ym>4)) or np.any((yr<0)|(yr>3)):raise ValueError('Las clases de dominio deben estar entre 0-4 y las de recomendación entre 0-3.')
    order=np.arange(len(df));np.random.shuffle(order)
    train_end=max(4,min(len(order)-2,int(len(order)*.70)))
    val_end=max(train_end+1,min(len(order)-1,int(len(order)*.85)))
    train_idx,val_idx,test_idx=order[:train_end],order[train_end:val_end],order[val_end:]
    if len(val_idx)<1 or len(test_idx)<1:raise ValueError('No fue posible separar registros de validación y prueba; agrega más estudiantes al dataset.')
    mean=x[train_idx].mean(axis=0);std=x[train_idx].std(axis=0);std[std<1e-6]=1
    x=(x-mean)/std
    # Escala las señales temporales sin alterar el orden de los eventos.
    seq[:,:,0]=seq[:,:,0]/7.0
    tx=torch.tensor(x,dtype=torch.float32);ts=torch.tensor(seq,dtype=torch.float32)
    tc=torch.tensor(yc);tm=torch.tensor(ym,dtype=torch.long);td=torch.tensor(yd);tr=torch.tensor(yr,dtype=torch.long)
    loader=DataLoader(TensorDataset(tx[train_idx],ts[train_idx],tc[train_idx],tm[train_idx],td[train_idx],tr[train_idx]),batch_size=min(16,len(train_idx)),shuffle=True)
    model=MultiTaskNet(len(TABULAR_FEATURES));optimizer=torch.optim.AdamW(model.parameters(),lr=.006,weight_decay=1e-4)
    scheduler=torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer,mode='min',factor=.5,patience=3,min_lr=1e-5)
    bce=nn.BCEWithLogitsLoss();ce=nn.CrossEntropyLoss();best=float('inf');best_state=None;patience=10;wait=0
    set_run(run_id,status='running',epoch=0,total_epochs=max_epochs,started_at=now_iso(),error=None)
    for epoch in range(1,max_epochs+1):
        model.train();losses=[]
        for xb,sb,ycb,ymb,ydb,yrb in loader:
            optimizer.zero_grad();out=model(xb,sb)
            loss=bce(out['completion'],ycb)+ce(out['mastery'],ymb)+bce(out['dropout'],ydb)+ce(out['recommendation'],yrb)
            loss.backward();torch.nn.utils.clip_grad_norm_(model.parameters(),1.0);optimizer.step();losses.append(float(loss.detach()))
        model.eval()
        with torch.no_grad():
            val=model(tx[val_idx],ts[val_idx]);val_loss=float((bce(val['completion'],tc[val_idx])+ce(val['mastery'],tm[val_idx])+bce(val['dropout'],td[val_idx])+ce(val['recommendation'],tr[val_idx])).item())
        scheduler.step(val_loss)
        if val_loss<best:
            best=val_loss;best_state={k:v.detach().cpu().clone() for k,v in model.state_dict().items()};wait=0
        else:wait+=1
        if epoch==1 or epoch%5==0:set_run(run_id,status='running',epoch=epoch,loss=float(np.mean(losses)),metrics_json=json.dumps({'validation_loss':val_loss,'best_validation_loss':best}))
        if wait>=patience:break
    if best_state:model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        out=model(tx[test_idx],ts[test_idx]);pc=torch.sigmoid(out['completion']).numpy();pdro=torch.sigmoid(out['dropout']).numpy();pm=out['mastery'].argmax(dim=1).numpy();pr=out['recommendation'].argmax(dim=1).numpy()
    accuracy=float(((pc>=.5)==(yc[test_idx]>=.5)).mean());drop_acc=float(((pdro>=.5)==(yd[test_idx]>=.5)).mean());mastery_acc=float((pm==ym[test_idx]).mean());recommendation_acc=float((pr==yr[test_idx]).mean())
    try:
        from sklearn.metrics import f1_score,roc_auc_score,brier_score_loss
        f1=float(f1_score(ym[test_idx],pm,average='macro',zero_division=0));roc=float(roc_auc_score(yc[test_idx],pc)) if len(set(yc[test_idx]))>1 else None;brier=float(brier_score_loss(yc[test_idx],pc))
    except Exception:f1=mastery_acc;roc=None;brier=float(np.mean((pc-yc[test_idx])**2))
    metrics={'completion_accuracy':round(accuracy,4),'completion_roc_auc':round(roc,4) if roc is not None else None,'completion_brier':round(brier,4),'mastery_macro_f1':round(f1,4),'mastery_accuracy':round(mastery_acc,4),'dropout_accuracy':round(drop_acc,4),'recommendation_accuracy':round(recommendation_acc,4),'train_records':int(len(train_idx)),'validation_records':int(len(val_idx)),'test_records':int(len(test_idx)),'best_validation_loss':round(best,5),'epochs_completed':epoch,'baseline_notice':'Métricas sobre un dataset sintético DEMO; no representan rendimiento real.'}
    artifacts=Path(__file__).resolve().parents[1]/'data'/'models';artifacts.mkdir(exist_ok=True)
    artifact=artifacts/f'edumaster-{run_id}.pt';torch.save(model.state_dict(),artifact)
    scaler=artifacts/f'edumaster-{run_id}-scaler.npz';np.savez(scaler,mean=mean,std=std,tabular_columns=np.array(TABULAR_FEATURES),sequence_columns=np.array(SEQUENCE_FEATURES))
    card={'model_name':'EduMaster Multi-Task Learning Network','version':f'demo-{datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")}','framework':f'PyTorch {torch.__version__}','architecture':'Tabular branch 9→64→32 + temporal GRU (5 events × 3 signals) → fusion 48→32 + LayerNorm/Dropout → completion Sigmoid, mastery Softmax(5), dropout-risk Sigmoid, recommendation ranking(4)','tabular_features':TABULAR_FEATURES,'sequence_features':SEQUENCE_FEATURES,'targets':TARGETS,'recommendation_classes':{'0':'reforzar dominio de competencias','1':'reforzar progreso y finalización','2':'acompañamiento por señal de desconexión','3':'continuar con la siguiente etapa de la ruta'},'mastery_classes':{'0':'Principiante','1':'Elemental','2':'Intermedio','3':'Avanzado','4':'Experto'},'dataset_id':dataset_id,'dataset_records':len(df),'split':'reproducible shuffled 70/15/15 (rounded for small datasets); use temporal and student-group split for institutional approval (DEMO only)','metrics':metrics,'limitations':['Synthetic recommendation target and DEMO labels only','No institutional outcome validation','Random split is for engineering smoke tests, not production evaluation','Predictions require human review','Not for sanctions, grading or exclusion'],'created_at':now_iso()}
    card_path=artifacts/f'edumaster-{run_id}-model-card.json';card_path.write_text(json.dumps(card,ensure_ascii=False,indent=2),encoding='utf-8')
    version_id=uid();conn=connect()
    try:
        conn.execute('INSERT INTO model_versions VALUES(?,?,?,?,?,?,?,?,?,?)',(version_id,org_id,'EduMaster Multi-Task Learning Network',card['version'],str(artifact),dataset_id,json.dumps(metrics),'candidate','not_approved',now_iso()))
        conn.execute('UPDATE model_runs SET status="completed",epoch=?,total_epochs=?,loss=?,metrics_json=?,finished_at=?,error=NULL WHERE id=?',(epoch,max_epochs,best,json.dumps(metrics),now_iso(),run_id));conn.commit()
        try:
            import mlflow
            if os.getenv('MLFLOW_TRACKING_URI'):
                mlflow.set_tracking_uri(os.environ['MLFLOW_TRACKING_URI'])
                with mlflow.start_run(run_name=f'edumaster-{run_id}'):
                    mlflow.log_params({'model':'multitask_gru','dataset_id':dataset_id,'tabular_features':len(TABULAR_FEATURES),'sequence_length':5,'seed':42})
                    mlflow.log_metrics({k:v for k,v in metrics.items() if isinstance(v,(int,float)) and v is not None});mlflow.log_artifact(str(card_path))
        except Exception:pass
    finally:conn.close()
    print(json.dumps({'run_id':run_id,'metrics':metrics,'artifact':str(artifact)}));return metrics

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--run-id',required=True);parser.add_argument('--csv',required=True);parser.add_argument('--org-id',required=True);parser.add_argument('--dataset-id',required=True);parser.add_argument('--epochs',type=int,default=60)
    args=parser.parse_args()
    try:train(args.csv,args.run_id,args.org_id,args.dataset_id,args.epochs)
    except Exception as exc:
        set_run(args.run_id,status='failed',error=str(exc),finished_at=now_iso());raise
