/**
 * DashboardPage.jsx — Exact port of Lovable's Dashboard.tsx
 * Uses Tailwind + shared UI primitives (Card, Button, etc.)
 */
import { createElement, useState, useEffect, useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import Navigation from '../components/layout/Navigation';
import Footer from '../components/layout/Footer';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { useAuth } from '../context/AuthContext';
import { sessionApi } from '../services/api';
import { formatDateInIST, getCurrentISTHour, parseProjectDate } from '../lib/timezone';
import SessionCard from '../components/SessionCard';
import CreateSessionModal from '../components/CreateSessionModal';
import DataRetentionModal from '../components/DataRetentionModal';
import {
    Award, Mic, Brain, Target, TrendingUp, TrendingDown, BarChart3,
    Trophy, Star, Calendar, ArrowRight, Lightbulb, Plus, Sparkles, Flame, Clock, Loader2, CheckCircle2,
} from 'lucide-react';

let dashboardListRequestPromise = null;
let dashboardListRequestKey = '';
let dashboardListRequestAt = 0;

const STATUS_FILTER_OPTIONS = [
    { value: 'all', label: 'All statuses' },
    { value: 'creating', label: 'Preparing' },
    { value: 'ready', label: 'Ready' },
    { value: 'in-progress', label: 'Live' },
    { value: 'completed', label: 'Completed' },
    { value: 'interrupted', label: 'Interrupted' },
];

// ── Reusable quick stat strip card ──
function QuickStat({ icon: Icon, value, label, colorClass }) {
    return (
        <div className="flex items-center gap-2 sm:gap-2.5 bg-card/60 backdrop-blur-lg rounded-xl border border-white/10 p-2 sm:p-2.5">
            <div className={`w-8 h-8 rounded-lg ${colorClass} flex items-center justify-center shrink-0`}>
                {createElement(Icon, { className: 'w-4 h-4' })}
            </div>
            <div className="min-w-0">
                <p className="text-base sm:text-lg font-bold font-poppins leading-none truncate">{value}</p>
                <p className="text-[10px] sm:text-xs text-muted-foreground mt-0.5 leading-tight truncate">{label}</p>
            </div>
        </div>
    );
}

export default function DashboardPage() {
    const { user, logout } = useAuth();
    const navigate = useNavigate();

    const PAGE_SIZE = 5;
    const [sessions, setSessions] = useState([]);
    const [pagination, setPagination] = useState(null);
    const [summary, setSummary] = useState(null);
    const [page, setPage] = useState(1);
    const [statusFilter, setStatusFilter] = useState('all');
    const [searchTerm, setSearchTerm] = useState('');
    const [debouncedSearch, setDebouncedSearch] = useState('');
    const [dateRange, setDateRange] = useState({ from: '', to: '' });
    const [loading, setLoading] = useState(true);
    const [createOpen, setCreateOpen] = useState(false);
    const [createSessionError, setCreateSessionError] = useState('');
    const [createSessionNotice, setCreateSessionNotice] = useState(null);
    const [highlightSessionId, setHighlightSessionId] = useState('');
    const [showRetention, setShowRetention] = useState(() => !localStorage.getItem('mm_retention_ack'));

    const handleRetentionAccept = () => {
        localStorage.setItem('mm_retention_ack', 'true');
        setShowRetention(false);
    };

    useEffect(() => {
        const id = setTimeout(() => setDebouncedSearch(searchTerm.trim()), 400);
        return () => clearTimeout(id);
    }, [searchTerm]);

    useEffect(() => {
        if (!createSessionError) {
            return undefined;
        }

        const id = setTimeout(() => setCreateSessionError(''), 7000);
        return () => clearTimeout(id);
    }, [createSessionError]);

    useEffect(() => {
        if (createSessionNotice?.type !== 'ready') {
            return undefined;
        }

        const id = setTimeout(() => {
            setCreateSessionNotice((current) => (current?.type === 'ready' ? null : current));
        }, 12000);

        return () => clearTimeout(id);
    }, [createSessionNotice]);

    // Greeting
    const firstName = user?.name?.split(' ')[0] || 'there';
    const hour = getCurrentISTHour();
    const greeting = hour < 12 ? 'Good Morning' : hour < 18 ? 'Good Afternoon' : 'Good Evening';
    const todayLabel = formatDateInIST(new Date(), { weekday: 'long', month: 'long', day: 'numeric' });

    // Derived stats
    const sortedSessions = [...sessions].sort((a, b) => {
        const bTime = parseProjectDate(b.created_at)?.getTime() || 0;
        const aTime = parseProjectDate(a.created_at)?.getTime() || 0;
        return bTime - aTime;
    });
    const totalSessions = summary?.total ?? pagination?.total ?? sessions.length;
    const completedSessionsCount = summary?.completed ?? sessions.filter(s => s.status === 'completed').length;
    const latestScored = summary?.latestCompleted || null;
    const previousScored = summary?.previousCompleted || null;
    const scoredSessions = [latestScored, previousScored].filter(Boolean);
    const hasScores = !!latestScored?.scores;
    const avgScore = summary?.averageScore ?? (
        scoredSessions.length > 0
            ? Math.round(scoredSessions.reduce((acc, s) => acc + (s.scores?.overall || 0), 0) / scoredSessions.length)
            : 0
    );
    const totalMinutes = summary?.totalMinutes ?? sessions.reduce((acc, s) => acc + (s.duration_selected || s.duration || 0), 0);

    // Calculate real metric deltas (latest vs previous scored session)
    const calcDelta = (key) => {
        if (!latestScored?.scores || !previousScored?.scores) return 0;
        return Math.round((latestScored.scores[key] || 0) - (previousScored.scores[key] || 0));
    };

    // Score card metrics
    const metricIcons = [Award, Mic, Brain, Target];
    const metricGradients = ['from-primary to-primary-glow', 'from-secondary to-secondary-glow', 'from-accent to-accent-glow', 'from-primary to-accent'];
    const metricTitles = ['Overall Score', 'Fluency', 'Content Quality', 'Confidence'];
    const metrics = hasScores ? [
        { title: metricTitles[0], value: latestScored.scores.overall, change: calcDelta('overall'), icon: metricIcons[0], gradient: metricGradients[0] },
        { title: metricTitles[1], value: latestScored.scores.fluency, change: calcDelta('fluency'), icon: metricIcons[1], gradient: metricGradients[1] },
        { title: metricTitles[2], value: latestScored.scores.content_quality, change: calcDelta('content_quality'), icon: metricIcons[2], gradient: metricGradients[2] },
        { title: metricTitles[3], value: latestScored.scores.confidence, change: calcDelta('confidence'), icon: metricIcons[3], gradient: metricGradients[3] },
    ] : [];

    const skillScores = latestScored?.scores?.skills || latestScored?.report?.skill_scores;

    // Fetch sessions
    const sessionsRef = useRef(sessions);
    const sessionsSectionRef = useRef(null);
    sessionsRef.current = sessions;

    const clearFiltersForNewSession = useCallback(() => {
        setPage(1);
        setStatusFilter('all');
        setSearchTerm('');
        setDebouncedSearch('');
        setDateRange({ from: '', to: '' });
    }, []);

    const scrollToSession = useCallback((sessionId) => {
        if (!sessionId) {
            return;
        }

        window.requestAnimationFrame(() => {
            const target = document.getElementById(`session-card-${sessionId}`);
            if (target) {
                target.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
        });
    }, []);

    const focusSessionList = useCallback(() => {
        window.requestAnimationFrame(() => {
            sessionsSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
    }, []);

    const fetchSessions = useCallback(async () => {
        const query = {
            page,
            limit: PAGE_SIZE,
        };

        if (statusFilter !== 'all') {
            query.status = statusFilter;
        }
        if (debouncedSearch) {
            query.search = debouncedSearch;
        }
        if (dateRange.from) {
            query.from = dateRange.from;
        }
        if (dateRange.to) {
            query.to = dateRange.to;
        }

        const requestKey = JSON.stringify(query);
        const now = Date.now();

        // Dev StrictMode remounts can trigger duplicate immediate calls with same query.
        if (dashboardListRequestKey === requestKey && (now - dashboardListRequestAt) < 800) {
            return;
        }

        if (dashboardListRequestPromise && dashboardListRequestKey === requestKey) {
            try {
                const res = await dashboardListRequestPromise;
                const fetchedSessions = Array.isArray(res.data) ? res.data : [];

                const shouldKeepPendingCreating = statusFilter === 'all' || statusFilter === 'creating';
                const pendingCreating = shouldKeepPendingCreating
                    ? sessionsRef.current.filter((item) => item?._createRequestId && item?.status === 'creating')
                    : [];

                const mergedSessions = [...pendingCreating, ...fetchedSessions];
                const deduped = [];
                const seenIds = new Set();

                for (const session of mergedSessions) {
                    if (!session?.id || seenIds.has(session.id)) {
                        continue;
                    }
                    seenIds.add(session.id);
                    deduped.push(session);
                }

                setSessions(deduped);
                setPagination(res.meta || null);
                setSummary(res.summary || null);
            } catch {
                /* silent */
            }
            return;
        }

        setLoading(true);
        dashboardListRequestKey = requestKey;
        dashboardListRequestAt = now;

        const requestPromise = sessionApi.list(query);
        dashboardListRequestPromise = requestPromise;

        try {
            const res = await requestPromise;
            const fetchedSessions = Array.isArray(res.data) ? res.data : [];

            const shouldKeepPendingCreating = statusFilter === 'all' || statusFilter === 'creating';
            const pendingCreating = shouldKeepPendingCreating
                ? sessionsRef.current.filter((item) => item?._createRequestId && item?.status === 'creating')
                : [];

            // Keep optimistic cards visible until the create API call resolves.
            const mergedSessions = [...pendingCreating, ...fetchedSessions];
            const deduped = [];
            const seenIds = new Set();

            for (const session of mergedSessions) {
                if (!session?.id) {
                    continue;
                }
                if (seenIds.has(session.id)) {
                    continue;
                }
                seenIds.add(session.id);
                deduped.push(session);
            }

            setSessions(deduped);
            setPagination(res.meta || null);
            setSummary(res.summary || null);
        } catch {
            /* silent */
        } finally {
            if (dashboardListRequestPromise === requestPromise) {
                dashboardListRequestPromise = null;
            }
            setLoading(false);
        }
    }, [PAGE_SIZE, page, statusFilter, debouncedSearch, dateRange.from, dateRange.to]);

    useEffect(() => {
        fetchSessions();
    }, [fetchSessions]);

    // Poll only while sessions are being created (live sessions do not need dashboard polling).
    useEffect(() => {
        const hasCreating = sessions.some(s => s.status === 'creating');
        if (hasCreating) {
            const id = setInterval(() => {
                if (document.visibilityState === 'visible') {
                    fetchSessions();
                }
            }, 20000);
            return () => clearInterval(id);
        }
    }, [sessions, fetchSessions]);

    const handleCreateSession = useCallback((payload) => {
        if (!payload) {
            return;
        }

        if (payload.type === 'optimistic' && payload.session) {
            setCreateSessionError('');
            clearFiltersForNewSession();
            setCreateSessionNotice({
                type: 'creating',
                requestId: payload.requestId,
                sessionId: payload.session.id,
            });
            setSessions((prev) => [payload.session, ...prev]);
            focusSessionList();
            return;
        }

        if (payload.type === 'resolved' && payload.session) {
            setCreateSessionError('');
            clearFiltersForNewSession();
            setCreateSessionNotice({
                type: 'ready',
                requestId: payload.requestId,
                sessionId: payload.session.id,
            });
            setHighlightSessionId(payload.session.id);
            setSessions((prev) => {
                const filtered = prev.filter((item) => (
                    item?.id !== payload.session.id
                    && item?._createRequestId !== payload.requestId
                ));
                return [payload.session, ...filtered];
            });
            scrollToSession(payload.session.id);
            setTimeout(() => {
                setHighlightSessionId((current) => (current === payload.session.id ? '' : current));
            }, 12000);
            setTimeout(fetchSessions, 3000);
            return;
        }

        if (payload.type === 'failed') {
            if (payload.requestId) {
                setSessions((prev) => prev.filter((item) => item?._createRequestId !== payload.requestId));
            }
            setCreateSessionNotice(null);
            setCreateSessionError(payload.error || 'Failed to create session. Please try again.');
            return;
        }

        const fallbackSession = payload.session || payload;
        if (fallbackSession && typeof fallbackSession === 'object') {
            setCreateSessionError('');
            setCreateSessionNotice({
                type: 'ready',
                requestId: payload.requestId,
                sessionId: fallbackSession.id,
            });
            setSessions((prev) => [fallbackSession, ...prev]);
            setTimeout(fetchSessions, 3000);
        }
    }, [clearFiltersForNewSession, fetchSessions, focusSessionList, scrollToSession]);

    // eslint-disable-next-line no-unused-vars
    const handleLogout = () => { logout(); navigate('/'); };

    const achievementIcons = [Star, Award, Calendar];
    const achievements = [
        { title: 'First Step', desc: 'Complete your first interview', unlocked: completedSessionsCount >= 1 },
        { title: 'High Achiever', desc: 'Score 80+ on any interview', unlocked: (latestScored?.scores?.overall || 0) >= 80 },
        { title: 'Consistent', desc: 'Complete 5 interviews', unlocked: completedSessionsCount >= 5 },
    ];

    const recommendations = (() => {
        const behavioral = latestScored?.ai_suggestions_behavioral || [];
        const technical = latestScored?.ai_suggestions_technical || [];
        const all = [
            ...behavioral.map(s => ({ title: 'Behavioral', desc: s })),
            ...technical.map(s => ({ title: 'Technical', desc: s })),
        ];
        if (all.length > 0) return all.slice(0, 4);
        // Fallback for no scored sessions
        return [
            { title: 'Work on Pacing', desc: 'Try to speak at a consistent pace throughout' },
            { title: 'Use the STAR Method', desc: 'Structure your behavioral answers clearly' },
            { title: 'Research the Company', desc: 'Tailor answers to the company\'s values' },
        ];
    })();

    const filtersDirty = statusFilter !== 'all' || Boolean(searchTerm.trim()) || Boolean(dateRange.from) || Boolean(dateRange.to);
    const showingStart = pagination
        ? (pagination.total === 0 ? 0 : (pagination.page - 1) * pagination.limit + 1)
        : (sortedSessions.length === 0 ? 0 : 1);
    const showingEnd = pagination
        ? Math.min(pagination.total, pagination.page * pagination.limit)
        : sortedSessions.length;
    const showingLabel = pagination
        ? (pagination.total === 0
            ? 'No sessions match your filters'
            : `Showing ${showingStart}-${showingEnd} of ${pagination.total}`)
        : (sortedSessions.length === 0
            ? 'No sessions yet'
            : `Showing ${showingStart}-${showingEnd}`);
    const isListRefreshing = loading && sortedSessions.length > 0;

    const handleStatusChange = (value) => {
        setStatusFilter(value);
        setPage(1);
    };

    const handleDateChange = (field, value) => {
        setDateRange(prev => ({ ...prev, [field]: value }));
        setPage(1);
    };

    const handleResetFilters = () => {
        setStatusFilter('all');
        setSearchTerm('');
        setDateRange({ from: '', to: '' });
        setPage(1);
    };

    return (
        <div className="min-h-screen bg-background font-poppins">
            {/* ── Shared global Navigation (has user email, profile icon, sign out) ── */}
            <Navigation />

            <div className="relative pt-14 sm:pt-16">
                {/* Background accents */}
                <div className="absolute inset-0 pointer-events-none overflow-hidden">
                    <div className="absolute top-20 -left-32 w-96 h-96 bg-primary/5 rounded-full blur-3xl" />
                    <div className="absolute top-40 -right-32 w-96 h-96 bg-accent/5 rounded-full blur-3xl" />
                </div>

                <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 sm:py-8 lg:py-10 relative z-10">

                    {/* ── Greeting header ── */}
                    <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-4 mb-8 sm:mb-10">
                        <div className="space-y-1">
                            <p className="text-xs sm:text-sm text-muted-foreground font-montserrat">{todayLabel}</p>
                            <h1 className="text-2xl sm:text-3xl lg:text-4xl font-poppins font-bold">
                                {greeting}, <span className="text-neon-blue">{firstName}</span>
                            </h1>
                        </div>
                        <Button onClick={() => setCreateOpen(true)} className="group w-full sm:w-auto">
                            <Plus className="w-4 h-4 mr-2" />
                            <span className="text-sm">New Practice Session</span>
                            <ArrowRight className="w-4 h-4 ml-2 group-hover:translate-x-1 transition-transform" />
                        </Button>
                    </div>





                    {/* ── Two-column layout: sessions + sidebar ── */}
                    <div className="grid grid-cols-1 lg:grid-cols-5 gap-6 lg:gap-8">

                        {/* Sessions list */}
                        <div ref={sessionsSectionRef} className="lg:col-span-3 space-y-4">
                            <div className="space-y-3">
                                <div className="flex items-center justify-between">
                                    <h2 className="text-base sm:text-lg font-semibold font-poppins">Practice Sessions</h2>
                                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                                        {isListRefreshing && (
                                            <span className="inline-flex items-center gap-1">
                                                <Loader2 className="w-3 h-3 animate-spin" /> Refreshing
                                            </span>
                                        )}
                                        <span>{pagination?.total ?? totalSessions} total</span>
                                    </div>
                                </div>

                                <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                                    <Input
                                        type="search"
                                        value={searchTerm}
                                        onChange={(e) => { setSearchTerm(e.target.value); setPage(1); }}
                                        placeholder="Search role or company"
                                        className="h-10 text-sm"
                                    />
                                    <select
                                        className="h-10 rounded-lg border border-border bg-background px-3 text-sm"
                                        value={statusFilter}
                                        onChange={(e) => handleStatusChange(e.target.value)}
                                    >
                                        {STATUS_FILTER_OPTIONS.map((option) => (
                                            <option key={option.value} value={option.value}>{option.label}</option>
                                        ))}
                                    </select>
                                    <Input
                                        type="date"
                                        value={dateRange.from}
                                        onChange={(e) => handleDateChange('from', e.target.value)}
                                        className="h-10 text-sm"
                                    />
                                    <Input
                                        type="date"
                                        value={dateRange.to}
                                        onChange={(e) => handleDateChange('to', e.target.value)}
                                        className="h-10 text-sm"
                                    />
                                </div>

                                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-[11px] text-muted-foreground">
                                    <span>{showingLabel}</span>
                                    <Button
                                        size="sm"
                                        variant="ghost"
                                        className="w-full sm:w-auto"
                                        onClick={handleResetFilters}
                                        disabled={!filtersDirty}
                                    >
                                        Reset filters
                                    </Button>
                                </div>
                            </div>

                            {createSessionError && (
                                <Card className="p-3 border-destructive/30 bg-destructive/10">
                                    <p className="text-xs sm:text-sm text-destructive">{createSessionError}</p>
                                </Card>
                            )}

                            {createSessionNotice?.type === 'creating' && (
                                <Card className="p-3.5 border-primary/25 bg-gradient-to-r from-primary/[0.07] to-violet-500/[0.05]">
                                    <div className="flex items-center gap-3">
                                        <div className="w-8 h-8 rounded-lg bg-primary/15 flex items-center justify-center shrink-0">
                                            <Sparkles className="w-4 h-4 text-primary animate-pulse" />
                                        </div>
                                        <div className="flex-1 min-w-0">
                                            <p className="text-xs sm:text-sm font-semibold text-primary leading-tight">AI is building your interview</p>
                                            <p className="text-[11px] text-muted-foreground mt-0.5">
                                                Parsing resume · Analyzing JD · Generating questions…
                                            </p>
                                        </div>
                                        <Loader2 className="w-4 h-4 animate-spin text-primary/60 shrink-0" />
                                    </div>
                                </Card>
                            )}

                            {createSessionNotice?.type === 'ready' && (
                                <Card className="p-3 border-secondary/30 bg-secondary/10">
                                    <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5">
                                        <div className="flex items-start gap-2.5">
                                            <CheckCircle2 className="w-4 h-4 mt-0.5 text-secondary shrink-0" />
                                            <div className="space-y-0.5">
                                                <p className="text-xs sm:text-sm font-semibold text-secondary">Session ready</p>
                                                <p className="text-[11px] sm:text-xs text-muted-foreground">
                                                    Start Interview from the highlighted card below.
                                                </p>
                                            </div>
                                        </div>
                                        {createSessionNotice.sessionId && (
                                            <Button
                                                size="sm"
                                                variant="outline"
                                                onClick={() => scrollToSession(createSessionNotice.sessionId)}
                                                className="w-full sm:w-auto"
                                            >
                                                Show session
                                            </Button>
                                        )}
                                    </div>
                                </Card>
                            )}

                            {loading && sortedSessions.length === 0 ? (
                                <Card className="p-8 text-center">
                                    <div className="w-6 h-6 border-2 border-primary border-t-transparent rounded-full animate-spin mx-auto" />
                                </Card>
                            ) : sortedSessions.length === 0 ? (
                                <Card className="p-8 sm:p-12 text-center">
                                    <div className="space-y-4">
                                        <div className="w-16 h-16 mx-auto rounded-2xl bg-primary/10 flex items-center justify-center">
                                            <Mic className="w-8 h-8 text-primary" />
                                        </div>
                                        <h3 className="font-semibold text-base sm:text-lg">No sessions yet</h3>
                                        <p className="text-muted-foreground text-sm max-w-sm mx-auto">Start your first AI-powered mock interview to begin improving.</p>
                                        <Button onClick={() => setCreateOpen(true)}>
                                            <Plus className="w-4 h-4 mr-2" /> Start First Interview
                                        </Button>
                                    </div>
                                </Card>
                            ) : (
                                <div className="space-y-3">
                                    {sortedSessions.map((session) => (
                                        <div
                                            key={session.id}
                                            id={`session-card-${session.id}`}
                                            className={session.id === highlightSessionId ? 'rounded-2xl ring-2 ring-secondary/35 ring-offset-2 ring-offset-background transition-all duration-500' : ''}
                                        >
                                            <SessionCard session={session} />
                                        </div>
                                    ))}
                                </div>
                            )}

                            {pagination && pagination.totalPages > 1 && (
                                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pt-1">
                                    <p className="text-xs text-muted-foreground">
                                        Page {pagination.page} of {pagination.totalPages}
                                    </p>
                                    <div className="flex gap-2">
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            disabled={!pagination.hasPrev || loading}
                                            onClick={() => setPage((prev) => Math.max(1, prev - 1))}
                                        >
                                            Previous
                                        </Button>
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            disabled={!pagination.hasNext || loading}
                                            onClick={() => setPage((prev) => prev + 1)}
                                        >
                                            Next
                                        </Button>
                                    </div>
                                </div>
                            )}
                        </div>

                        {/* Sidebar — sticky on desktop */}
                        <div className="lg:col-span-2 space-y-4 lg:sticky lg:top-20 lg:self-start">

                            {/* ── Quick stats strip (Moved to sidebar) ── */}
                            <div className="grid grid-cols-3 gap-2 animate-slide-up" style={{ animationDelay: '0.2s' }}>
                                <QuickStat icon={Flame} value={totalSessions} label="Sessions" colorClass="bg-primary/15 text-primary" />
                                <QuickStat icon={BarChart3} value={avgScore || '—'} label="Avg Score" colorClass="bg-secondary/15 text-secondary" />
                                <QuickStat icon={Clock} value={`${totalMinutes}m`} label="Practice" colorClass="bg-accent/15 text-accent" />
                            </div>

                            {/* ── Score cards (2x2 grid in sidebar) ── */}
                            {hasScores && (
                                <Card className="animate-slide-up" style={{ animationDelay: '0.25s' }}>
                                    <CardHeader className="pb-2">
                                        <CardTitle className="flex items-center gap-2 text-sm">
                                            <Target className="w-4 h-4 text-primary" /> Overall Performance
                                        </CardTitle>
                                    </CardHeader>
                                    <CardContent className="space-y-3">
                                        <div className="grid grid-cols-2 gap-3">
                                            {metrics.map((metric, i) => (
                                                <Card key={i} className="group relative overflow-hidden bg-card/40 border-white/5">
                                                    <div className={`absolute inset-0 bg-gradient-to-br ${metric.gradient} opacity-[0.04] group-hover:opacity-[0.1] transition-opacity duration-500`} />
                                                    <div className="p-3 relative">
                                                        <div className="flex items-center gap-3">
                                                            {/* Left side: Big Logo */}
                                                            <div className={`w-10 h-10 rounded-xl bg-gradient-to-br ${metric.gradient} flex items-center justify-center opacity-80 shrink-0`}>
                                                                <metric.icon className="w-5 h-5 text-white" />
                                                            </div>

                                                            {/* Right side: Title, Score, Trend */}
                                                            <div className="flex-1 min-w-0 flex flex-col justify-center">
                                                                <p className="text-[10px] text-muted-foreground uppercase tracking-wider font-semibold line-clamp-1 mb-1">{metric.title}</p>

                                                                <div className="flex items-baseline justify-between gap-2">
                                                                    <div className="flex items-baseline gap-1">
                                                                        <span className="text-xl sm:text-2xl font-bold font-poppins leading-none">{metric.value}</span>
                                                                        <span className="text-[10px] text-muted-foreground">/100</span>
                                                                    </div>
                                                                    <div className={`flex items-center text-[10px] font-medium ${metric.change > 0 ? 'text-secondary' : 'text-destructive'}`}>
                                                                        {metric.change > 0 ? <TrendingUp className="w-2.5 h-2.5 mr-0.5" /> : <TrendingDown className="w-2.5 h-2.5 mr-0.5" />}
                                                                        {Math.abs(metric.change)}
                                                                    </div>
                                                                </div>
                                                            </div>
                                                        </div>

                                                        {/* Bottom: Progress Bar spanning full width */}
                                                        <div className="h-1 w-full rounded-full bg-muted/50 overflow-hidden mt-3">
                                                            <div className={`h-full rounded-full bg-gradient-to-r ${metric.gradient} transition-all duration-1000`} style={{ width: `${metric.value}%` }} />
                                                        </div>
                                                    </div>
                                                </Card>
                                            ))}
                                        </div>
                                    </CardContent>
                                </Card>
                            )}

                            {/* Skill analysis */}
                            {skillScores && (
                                <Card className="animate-slide-up" style={{ animationDelay: '0.3s' }}>
                                    <CardHeader className="pb-2">
                                        <CardTitle className="flex items-center gap-2 text-sm">
                                            <BarChart3 className="w-4 h-4 text-secondary" /> Skill Breakdown
                                        </CardTitle>
                                    </CardHeader>
                                    <CardContent className="space-y-3">
                                        {[
                                            { label: 'Technical', value: skillScores.technological_knowledge || skillScores.technical_knowledge || 0, color: 'bg-primary' },
                                            { label: 'Communication', value: skillScores.communication || 0, color: 'bg-secondary' },
                                            { label: 'Problem Solving', value: skillScores.problem_solving || 0, color: 'bg-accent' },
                                            { label: 'Leadership', value: skillScores.leadership || 0, color: 'bg-primary' },
                                            { label: 'Cultural Fit', value: skillScores.cultural_fit || 0, color: 'bg-secondary' },
                                        ].map(skill => (
                                            <div key={skill.label} className="space-y-1">
                                                <div className="flex justify-between text-xs">
                                                    <span className="text-muted-foreground">{skill.label}</span>
                                                    <span className="font-semibold">{skill.value}%</span>
                                                </div>
                                                <div className="h-1.5 rounded-full bg-muted overflow-hidden">
                                                    <div className={`h-full rounded-full ${skill.color} transition-all duration-700`} style={{ width: `${skill.value}%` }} />
                                                </div>
                                            </div>
                                        ))}
                                    </CardContent>
                                </Card>
                            )}

                            {/* Achievements */}
                            <Card className="animate-slide-up" style={{ animationDelay: '0.4s' }}>
                                <CardHeader className="pb-2">
                                    <CardTitle className="flex items-center gap-2 text-sm">
                                        <Trophy className="w-4 h-4 text-accent" /> Achievements
                                    </CardTitle>
                                </CardHeader>
                                <CardContent className="space-y-3">
                                    {achievements.map((a, i) => {
                                        const Icon = achievementIcons[i];
                                        return (
                                            <div key={i} className={`flex items-center gap-3 p-2 rounded-lg transition-colors ${a.unlocked ? 'bg-secondary/5' : 'opacity-50'}`}>
                                                <div className={`w-9 h-9 rounded-lg flex items-center justify-center shrink-0 ${a.unlocked ? 'bg-gradient-to-br from-secondary to-secondary-glow' : 'bg-muted'}`}>
                                                    <Icon className={`w-4 h-4 ${a.unlocked ? 'text-white' : 'text-muted-foreground'}`} />
                                                </div>
                                                <div className="min-w-0">
                                                    <p className="font-medium text-xs sm:text-sm">{a.title}</p>
                                                    <p className="text-[10px] sm:text-xs text-muted-foreground">{a.desc}</p>
                                                </div>
                                                {a.unlocked && <Sparkles className="w-3 h-3 text-secondary ml-auto shrink-0" />}
                                            </div>
                                        );
                                    })}
                                </CardContent>
                            </Card>

                            {/* AI Recommendations */}
                            <Card className="animate-slide-up border-primary/20" style={{ animationDelay: '0.5s' }}>
                                <CardHeader className="pb-2">
                                    <CardTitle className="flex items-center gap-2 text-sm">
                                        <Lightbulb className="w-4 h-4 text-primary" /> AI Recommendations
                                    </CardTitle>
                                </CardHeader>
                                <CardContent className="space-y-2">
                                    {recommendations.map((r, i) => (
                                        <div key={i} className="flex items-start gap-3 p-2 rounded-lg hover:bg-muted/50 transition-colors cursor-pointer">
                                            <div className="w-1.5 h-1.5 rounded-full bg-primary mt-1.5 shrink-0" />
                                            <div>
                                                <p className="font-medium text-xs sm:text-sm">{r.title}</p>
                                                <p className="text-[10px] sm:text-xs text-muted-foreground">{r.desc}</p>
                                            </div>
                                        </div>
                                    ))}
                                </CardContent>
                            </Card>
                        </div>
                    </div>
                </div>
            </div>

            <CreateSessionModal open={createOpen} onOpenChange={setCreateOpen} onSessionCreated={handleCreateSession} />
            <DataRetentionModal open={showRetention} onAccept={handleRetentionAccept} />
            <Footer />
        </div>
    );
}
