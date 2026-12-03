from __future__ import annotations
import argparse, json, random, sys
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import connect, uid, now_iso

FEATURES = ['assessment_mean', 'completion_ratio', 'active_days_14d', 'late_submissions_30d']
RISK_LABELS = ['Bajo', 'Medio', 'Alto']

class AcademicRiskNet(nn.Module):
    """Red Feedforward: 4 entradas -> 16 -> 8 -> 3 clases de riesgo."""
    def __init__(self):
        super().__init__()
        self.network = nn.Sequential(
            nn.Linear(4, 16), nn.ReLU(),
            nn.Linear(16, 8), nn.ReLU(),
            nn.Linear(8, 3)
        )
    def forward(self, x):
        return self.network(x)

def set_run(run_id, **values):
    conn=connect()
    try:
        sets=','.join(f'{k}=?' for k in values)
        conn.execute(f'UPDATE model_runs SET {sets} WHERE id=?',(*values.values(),run_id));conn.commit()
    finally: conn.close()

def train(csv_path:str,run_id:str,org_id:str,dataset_id:str,max_epochs=30):
    torch.manual_seed(42); np.random.seed(42); random.seed(42); torch.set_num_threads(1)
    df=pd.read_csv(csv_path)
    if len(df)<12: raise ValueError('Se requieren al menos 12 estudiantes para entrenar y evaluar la red.')
    for col in FEATURES:
        if col not in df.columns: raise ValueError(f'Falta la variable de entrada requerida: {col}')
    x=df[FEATURES].replace([np.inf,-np.inf],np.nan).fillna(0).astype('float32').to_numpy()
    # Etiquetado de referencia de riesgo. Es una etiqueta DEMO derivada de variables académicas,
    # no un diagnóstico institucional ni una etiqueta validada con resultados históricos.
    assessment=np.clip(x[:,0],0,1); completion=np.clip(x[:,1],0,1)
    activity=np.clip(x[:,2]/14,0,1); late=np.clip(x[:,3]/5,0,1)
    risk_score=(0.35*(1-assessment)+0.30*(1-completion)+0.20*(1-activity)+0.15*late)
    y=np.digitize(risk_score,[0.35,0.60]).astype('int64')
    order=np.arange(len(df)); np.random.shuffle(order)
    train_end=max(8,int(len(order)*.70)); val_end=max(train_end+2,int(len(order)*.85)); val_end=min(val_end,len(order)-1)
    train_idx,val_idx,test_idx=order[:train_end],order[train_end:val_end],order[val_end:]
    if len(val_idx)==0: val_idx=train_idx[-2:]
    if len(test_idx)==0: test_idx=val_idx
    mean=x[train_idx].mean(axis=0); std=x[train_idx].std(axis=0); std[std<1e-6]=1
    x=(x-mean)/std
    tx=torch.tensor(x,dtype=torch.float32); ty=torch.tensor(y,dtype=torch.long)
    loader=DataLoader(TensorDataset(tx[train_idx],ty[train_idx]),batch_size=min(16,len(train_idx)),shuffle=True)
    model=AcademicRiskNet(); optimizer=torch.optim.Adam(model.parameters(),lr=0.001)
    criterion=nn.CrossEntropyLoss(); best=float('inf'); best_state=None; patience=8; wait=0
    set_run(run_id,status='running',epoch=0,total_epochs=max_epochs,started_at=now_iso(),error=None)
    for epoch in range(1,max_epochs+1):
        model.train(); losses=[]
        for xb,yb in loader:
            optimizer.zero_grad(); logits=model(xb); loss=criterion(logits,yb); loss.backward(); optimizer.step(); losses.append(float(loss.detach()))
        model.eval()
        with torch.no_grad(): val_loss=float(criterion(model(tx[val_idx]),ty[val_idx]).item())
        if val_loss<best:
            best=val_loss; best_state={k:v.detach().cpu().clone() for k,v in model.state_dict().items()}; wait=0
        else: wait+=1
        # Publica métricas al terminar cada época para que el panel pueda seguir el entrenamiento en vivo.
        set_run(run_id,status='running',epoch=epoch,loss=float(np.mean(losses)),metrics_json=json.dumps({'validation_loss':val_loss,'best_validation_loss':best,'epoch':epoch}))
        if wait>=patience: break
    if best_state: model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad(): probs=torch.softmax(model(tx[test_idx]),dim=1).numpy(); pred=probs.argmax(axis=1)
    truth=y[test_idx]; accuracy=float((pred==truth).mean())
    try:
        from sklearn.metrics import precision_score,recall_score,f1_score,confusion_matrix
        precision=float(precision_score(truth,pred,average='macro',zero_division=0)); recall=float(recall_score(truth,pred,average='macro',zero_division=0)); f1=float(f1_score(truth,pred,average='macro',zero_division=0)); matrix=confusion_matrix(truth,pred,labels=[0,1,2]).tolist()
    except Exception:
        precision=recall=f1=accuracy; matrix=[[int(((truth==i)&(pred==j)).sum()) for j in range(3)] for i in range(3)]
    metrics={'accuracy':round(accuracy,4),'precision_macro':round(precision,4),'recall_macro':round(recall,4),'f1_macro':round(f1,4),'confusion_matrix':matrix,'class_labels':RISK_LABELS,'train_records':int(len(train_idx)),'validation_records':int(len(val_idx)),'test_records':int(len(test_idx)),'best_validation_loss':round(best,5),'epochs_completed':epoch,'baseline_notice':'Etiquetas de riesgo generadas con reglas DEMO; no representan validación institucional.'}
    artifacts=Path(__file__).resolve().parents[1]/'data'/'models'; artifacts.mkdir(exist_ok=True)
    artifact=artifacts/f'edumaster-{run_id}.pt'; torch.save(model.state_dict(),artifact)
    scaler=artifacts/f'edumaster-{run_id}-scaler.npz'; np.savez(scaler,mean=mean,std=std,feature_columns=np.array(FEATURES))
    card={'model_name':'EduMaster Academic Risk Feedforward','version':f'ffn-{datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")}','framework':f'PyTorch {torch.__version__}','architecture':'Feedforward 4 → 16 (ReLU) → 8 (ReLU) → 3 (Softmax)','input_features':FEATURES,'hidden_layers':[{'neurons':16,'activation':'ReLU'},{'neurons':8,'activation':'ReLU'}],'output_classes':RISK_LABELS,'optimizer':'Adam','learning_rate':0.001,'loss':'CrossEntropyLoss','dataset_id':dataset_id,'dataset_records':len(df),'epochs_requested':max_epochs,'metrics':metrics,'limitations':['Etiquetas derivadas mediante reglas DEMO','No hay validación con resultados institucionales históricos','Las predicciones requieren revisión docente','No usar para sanciones, calificaciones ni exclusión'],'created_at':now_iso()}
    card_path=artifacts/f'edumaster-{run_id}-model-card.json'; card_path.write_text(json.dumps(card,ensure_ascii=False,indent=2),encoding='utf-8')
    version_id=uid(); conn=connect()
    try:
        conn.execute('INSERT INTO model_versions VALUES(?,?,?,?,?,?,?,?,?,?)',(version_id,org_id,card['model_name'],card['version'],str(artifact),dataset_id,json.dumps(metrics),'candidate','not_approved',now_iso()))
        conn.execute('UPDATE model_runs SET status="completed",epoch=?,total_epochs=?,loss=?,metrics_json=?,finished_at=?,error=NULL WHERE id=?',(epoch,max_epochs,best,json.dumps(metrics),now_iso(),run_id)); conn.commit()
    finally: conn.close()
    print(json.dumps({'run_id':run_id,'metrics':metrics,'artifact':str(artifact)})); return metrics

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--run-id',required=True); parser.add_argument('--csv',required=True); parser.add_argument('--org-id',required=True); parser.add_argument('--dataset-id',required=True); parser.add_argument('--epochs',type=int,default=30)
    args=parser.parse_args()
    try: train(args.csv,args.run_id,args.org_id,args.dataset_id,args.epochs)
    except Exception as exc:
        import traceback; traceback.print_exc(); sys.exit(1)
