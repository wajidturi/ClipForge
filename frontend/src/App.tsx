import { QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Route, Routes } from 'react-router'
import { AppShell } from './app/AppShell'
import { NAV } from './app/nav'
import { makeQueryClient } from './lib/queryClient'
import { Brand } from './pages/Brand'
import { Create } from './pages/Create'
import { Creators } from './pages/Creators'
import { Live } from './pages/Live'
import { Dashboard } from './pages/Dashboard'
import { Jobs } from './pages/Jobs'
import { Library } from './pages/Library'
import { Review } from './pages/Review'
import { Schedule } from './pages/Schedule'
import { RunDetail } from './pages/RunDetail'
import { Settings } from './pages/Settings'
import { Studio } from './pages/Studio'
import { Welcome } from './pages/Welcome'
import { Insights } from './pages/Insights'
import { Placeholder } from './pages/Placeholder'
import { SourceDetail } from './pages/SourceDetail'
import { Sources } from './pages/Sources'

const queryClient = makeQueryClient()

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="welcome" element={<Welcome />} />
          <Route element={<AppShell />}>
            <Route index element={<Dashboard />} />
            <Route path="sources" element={<Sources />} />
            <Route path="sources/:id" element={<SourceDetail />} />
            <Route path="create" element={<Create />} />
            <Route path="runs/:id" element={<RunDetail />} />
            <Route path="shorts" element={<Library />} />
            <Route path="shorts/:id" element={<Studio />} />
            <Route path="review" element={<Review />} />
            <Route path="jobs" element={<Jobs />} />
            <Route path="settings" element={<Settings />} />
            <Route path="creators" element={<Creators />} />
            <Route path="live" element={<Live />} />
            <Route path="brand" element={<Brand />} />
            <Route path="schedule" element={<Schedule />} />
            <Route path="insights" element={<Insights />} />
            {NAV.filter((n) => n.phase).map((n) => (
              <Route
                key={n.to}
                path={n.to.slice(1)}
                element={<Placeholder navKey={n.key} phase={n.phase!} />}
              />
            ))}
            <Route path="*" element={<Dashboard />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
