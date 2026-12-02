/**
 * IncidentBoard — Main board component combining summary, form and list
 */
'use client';

import { useState } from 'react';
import dynamic from 'next/dynamic';
import { useIncidentList, useIncidentMutations, useIncidentSummary } from '@/lib/hooks/useIncidents';
import { useAuth } from '@/lib/auth';
import { IncidentForm } from './IncidentForm';
import { IncidentList } from './IncidentList';
import { IncidentSummary } from './IncidentSummary';
import type { IncidentBranch, IncidentCategory, IncidentStatus } from '@/lib/incidents-api';
import styles from './IncidentBoard.module.css';

// Keep the CSV analysis bundle out of the initial incidents-board payload.
const IncidentsAnalyzer = dynamic(
  () => import('@/components/incidents-analyzer').then((mod) => mod.IncidentsAnalyzer),
  {
    loading: () => <p role="status">Cargando analizador de incidencias…</p>,
  },
);

type Tab = 'board' | 'create' | 'analysis';

export function IncidentBoard() {
  const { user } = useAuth();
  const rank = user?.user.role_rank ?? 0;
  const [tab, setTab] = useState<Tab>('board');
  const { summary, loading: summaryLoading, error: summaryError, refresh: refreshSummary } = useIncidentSummary();
  const { incidents, loading: listLoading, error: listError, refresh: refreshList } = useIncidentList();
  const { create, transition, loading: mutationLoading, error: mutationError } = useIncidentMutations();

  async function handleCreate(data: { title: string; description: string; category: IncidentCategory; branch: IncidentBranch }) {
    const result = await create(data);
    if (result) {
      refreshList();
      refreshSummary();
      return true;
    }
    return false;
  }

  async function handleTransition(id: string, newStatus: IncidentStatus): Promise<boolean> {
    const result = await transition(id, newStatus);
    if (result) {
      refreshList();
      refreshSummary();
      return true;
    }
    return false;
  }

  return (
    <div className={styles.container}>
      <div className={styles.tabs}>
        <button
          className={`${styles.tab} ${tab === 'board' ? styles.tabActive : ''}`}
          onClick={() => setTab('board')}
        >
          Tablero
        </button>
        <button
          className={`${styles.tab} ${tab === 'create' ? styles.tabActive : ''}`}
          onClick={() => setTab('create')}
          disabled={rank < 1}
        >
          Registrar
        </button>
        <button
          className={`${styles.tab} ${tab === 'analysis' ? styles.tabActive : ''}`}
          onClick={() => setTab('analysis')}
        >
          Análisis CSV
        </button>
      </div>

      {mutationError && (
        <div className={styles.globalError} role="alert">{mutationError}</div>
      )}

      {tab === 'board' && (
        <div className={styles.boardGrid}>
          <aside className={styles.sidebar}>
            <IncidentSummary summary={summary} loading={summaryLoading} error={summaryError} />
          </aside>
          <section className={styles.main}>
            <IncidentList
              incidents={incidents}
              loading={listLoading}
              error={listError}
              onTransition={handleTransition}
              canUpdate={rank >= 2}
              onRefresh={() => { refreshList(); refreshSummary(); }}
            />
          </section>
        </div>
      )}

      {tab === 'create' && (
        <div className={styles.createView}>
          <IncidentForm onSubmit={handleCreate} loading={mutationLoading} />
        </div>
      )}

      {tab === 'analysis' && (
        <div className={styles.analysisView}>
          <IncidentsAnalyzer />
        </div>
      )}
    </div>
  );
}
