import React from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { AdversarialLabPage } from './pages/AdversarialLabPage';
import { AuditHealthPage } from './pages/AuditHealthPage';
import { BenchmarksPage } from './pages/BenchmarksPage';
import { CallDetailPage } from './pages/CallDetailPage';
import { CallsPage } from './pages/CallsPage';
import { FindingDetailPage } from './pages/FindingDetailPage';
import { FindingsPage } from './pages/FindingsPage';
import { LiveMonitorPage } from './pages/LiveMonitorPage';
import { OverviewPage } from './pages/OverviewPage';
import { PoliciesPage } from './pages/PoliciesPage';

export const App: React.FC = () => {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/live" element={<LiveMonitorPage />} />
          <Route path="/calls" element={<CallsPage />} />
          <Route path="/calls/:callId" element={<CallDetailPage />} />
          <Route path="/findings" element={<FindingsPage />} />
          <Route path="/findings/:findingId" element={<FindingDetailPage />} />
          <Route path="/policies" element={<PoliciesPage />} />
          <Route path="/adversarial" element={<AdversarialLabPage />} />
          <Route path="/benchmarks" element={<BenchmarksPage />} />
          <Route path="/audit" element={<AuditHealthPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
};

export default App;
