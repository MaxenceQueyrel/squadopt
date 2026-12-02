import { isAxiosError } from "axios";
import {
  CalendarDays,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  Pencil,
  RotateCcw,
  SlidersHorizontal,
  Trash2,
  UserX,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useShallow } from "zustand/shallow";
import { formatDay, isoToday } from "@/components/common/dates";
import {
  Button,
  Card,
  Columns,
  colors,
  IconButton,
  Menu,
  type MenuItem,
  PageHeader,
  Pill,
  priorityIcons,
  priorityTones,
  TabPanel,
  Tabs,
} from "@/components/common/ui";
import {
  OPTIMIZATION_PANEL_WIDTH,
  OptimizationPanel,
} from "@/components/projects/OptimizationPanel";
import { PhaseTimeline } from "@/components/projects/PhaseTimeline";
import { ProjectForm } from "@/components/projects/ProjectForm";
import { ProposalCard } from "@/components/projects/ProposalCard";
import { ProposalsCard } from "@/components/projects/ProposalsCard";
import { StaffingLaneCard } from "@/components/projects/StaffingLaneCard";
import { StartCandidatesStrip } from "@/components/projects/StartCandidatesStrip";
import {
  buildLanes,
  formatFte,
  projectSpan,
  projectStatus,
  projectStatusLabels,
  projectStatusTones,
  staffedFte,
  staffingBaseline,
} from "@/components/projects/staffing";
import { assignmentsApi, errorMessage, projectsApi, teamsApi } from "@/services/api";
import { knownSkillIds, useAppStore } from "@/store";
import { useAuthStore } from "@/store/authStore";
import type {
  Assignment,
  OptimizationRequest,
  OptimizationResponse,
  Project,
  Team,
  TeamProposal,
} from "@/types";

// On the same 0–5 scale as the score (a share of max_score) rather than relative to the best
// score: the best score can be zero or negative (negative affinities), while max_score is
// shared by the whole pool. Two decimals, unlike the score's one, so close teams still differ.
// A team at another start can outscore the best when the best wins on coverage instead.
function deltaVsBest(proposal: TeamProposal, best: Team): string {
  const maxScore = proposal.optimization_max_score;
  const loss =
    maxScore > 0
      ? (((best.optimization_score ?? 0) - proposal.optimization_score) / maxScore) * 5
      : 0;
  const amount = Math.abs(loss).toFixed(2);
  if (amount === "0.00") return "same score as best";
  return `${loss > 0 ? "−" : "+"}${amount} vs best`;
}

type ProjectTab = "staffing" | "proposals";

function parseTab(value: string | null): ProjectTab {
  return value === "proposals" ? value : "staffing";
}

export default function ProjectWorkspacePage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const {
    people,
    teams,
    tags,
    fetchPeople,
    fetchSkills,
    fetchTags,
    fetchProjects,
    fetchTeams,
    saveProject,
    deleteProject,
    deleteTeam,
  } = useAppStore();
  const skillOptions = useAppStore(useShallow(knownSkillIds));
  const canWriteProjects = useAuthStore((s) => s.permissions.has("projects:write"));
  const canDeleteProjects = useAuthStore((s) => s.permissions.has("projects:delete"));
  const canRunOptimization = useAuthStore((s) => s.permissions.has("optimization:run"));
  const canDeleteTeams = useAuthStore((s) => s.permissions.has("teams:delete"));
  const [project, setProject] = useState<Project | null>(null);
  const [assignments, setAssignments] = useState<Assignment[]>([]);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [optimizing, setOptimizing] = useState(false);
  const [result, setResult] = useState<OptimizationResponse | null>(null);
  const [resultRequest, setResultRequest] = useState<OptimizationRequest | null>(null);
  const [showAlternatives, setShowAlternatives] = useState(false);
  // A start picked in the strip other than the optimizer's; null shows the best team.
  const [selectedStart, setSelectedStart] = useState<string | null>(null);
  // Alternatives and other starts' teams are only persisted when applied; remembering the
  // saved id keeps a retried apply (e.g. after an FTE conflict) from saving one twice.
  const [savedProposalIds, setSavedProposalIds] = useState<Record<string, string>>({});
  const [reviewingId, setReviewingId] = useState<string | null>(null);
  const [savingCompletion, setSavingCompletion] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = parseTab(searchParams.get("tab"));
  // Replacing the entry keeps Back leaving the project instead of stepping through tabs.
  const showTab = (next: ProjectTab) =>
    setSearchParams(next === "proposals" ? { tab: next } : {}, { replace: true });

  useEffect(() => {
    fetchPeople();
    fetchSkills();
    fetchTags();
    fetchProjects();
    fetchTeams();
  }, [fetchPeople, fetchSkills, fetchTags, fetchProjects, fetchTeams]);

  useEffect(() => {
    setProject(null);
    setNotFound(false);
    setError(null);
    setResult(null);
    setReviewingId(null);
    projectsApi
      .get(id)
      .then(setProject)
      .catch((e) => {
        if (isAxiosError(e) && e.response?.status === 404) setNotFound(true);
        else setError(errorMessage(e));
      });
    assignmentsApi
      .list({ project_id: id })
      .then(setAssignments)
      .catch((e) => setError(errorMessage(e)));
  }, [id]);

  // A solve can outlive the page or its project; its result must not switch the tab (a
  // navigation) or show up once the user has moved on.
  const shownProjectId = useRef<string | null>(id);
  useEffect(() => {
    shownProjectId.current = id;
    return () => {
      shownProjectId.current = null;
    };
  }, [id]);

  if (notFound) {
    return (
      <div>
        <h1 style={{ margin: "0 0 1rem" }}>Project not found</h1>
        <p style={{ color: colors.muted }}>
          No project with id <code>{id}</code> exists in this organization.
        </p>
        <Link to="/projects">← Back to Projects</Link>
      </div>
    );
  }

  if (!project) {
    return error ? <p style={{ color: colors.danger }}>{error}</p> : <p>Loading…</p>;
  }

  const today = isoToday();
  const lanes = buildLanes(project, assignments);
  const { staffed, total } = staffedFte(lanes);
  const status = projectStatus(project, lanes, today);
  const span = projectSpan(project);
  const endedButOpen = status === "ended";
  const phased = project.phases.length > 1;
  // The store keeps teams in creation order.
  const proposals = teams.filter((t) => t.project_id === project.id).reverse();
  const reviewIndex = proposals.findIndex((t) => t.id === reviewingId);
  const reviewed = reviewIndex === -1 ? null : proposals[reviewIndex];

  // Applying a team found at another start moves the project's dates, so both are refetched.
  const applyTeam = async (teamId: string) => {
    await teamsApi.apply(teamId);
    const [applied, appliedAssignments] = await Promise.all([
      projectsApi.get(project.id),
      assignmentsApi.list({ project_id: project.id }),
    ]);
    setProject(applied);
    setAssignments(appliedAssignments);
  };

  const applyProposal = async (proposal: TeamProposal, key: string) => {
    let teamId = savedProposalIds[key];
    if (!teamId) {
      teamId = (await teamsApi.create({ project_id: project.id, ...proposal })).id;
      setSavedProposalIds((current) => ({ ...current, [key]: teamId }));
      fetchTeams();
    }
    await applyTeam(teamId);
  };

  const selectedTeam =
    result?.start_candidates.find((c) => c.start === selectedStart)?.team ?? null;

  // PUT replaces the whole project, so completion is saved with the full payload.
  const setCompletedAt = async (completedAt: string | null) => {
    const { id: projectId, ...draft } = project;
    setSavingCompletion(true);
    setError(null);
    try {
      await saveProject({ ...draft, completed_at: completedAt }, projectId);
      setProject(await projectsApi.get(projectId));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSavingCompletion(false);
    }
  };

  const menuItems: MenuItem[] = [];
  if (canWriteProjects) {
    menuItems.push(
      project.completed_at
        ? { label: "Reopen project", icon: RotateCcw, onSelect: () => setCompletedAt(null) }
        : { label: "Mark complete", icon: CircleCheck, onSelect: () => setCompletedAt(today) },
    );
  }
  if (canDeleteProjects) {
    menuItems.push({
      label: "Delete project",
      icon: Trash2,
      danger: true,
      onSelect: async () => {
        if (!confirm(`Delete ${project.name}?`)) return;
        await deleteProject(project.id);
        navigate("/projects");
      },
    });
  }

  return (
    <div style={{ marginRight: optimizing ? OPTIMIZATION_PANEL_WIDTH : 0 }}>
      <PageHeader
        breadcrumb={[{ label: "Projects", to: "/projects" }, { label: project.name }]}
        title={project.name}
        badges={
          <>
            <Pill tone={priorityTones[project.priority]} icon={priorityIcons[project.priority]}>
              {project.priority[0].toUpperCase() + project.priority.slice(1)} priority
            </Pill>
            <Pill tone={projectStatusTones[status]} dot>
              {projectStatusLabels[status]}
            </Pill>
            {project.excluded_tags.length > 0 && (
              <Pill tone="outline" icon={UserX}>
                Excludes: {project.excluded_tags.join(", ")}
              </Pill>
            )}
          </>
        }
        subtitle={project.description || undefined}
        actions={
          <>
            {canWriteProjects && (
              <Button icon={Pencil} onClick={() => setEditing(true)}>
                Edit
              </Button>
            )}
            {canRunOptimization && (
              <Button
                variant="primary"
                icon={SlidersHorizontal}
                onClick={() => setOptimizing(true)}
              >
                Optimize staffing
              </Button>
            )}
            {menuItems.length > 0 && (
              <Menu
                items={menuItems}
                ariaLabel={`More actions for ${project.name}`}
                variant="secondary"
              />
            )}
          </>
        }
      />

      {endedButOpen && span && (
        <Banner
          actions={
            canWriteProjects && (
              <>
                <Button onClick={() => setEditing(true)}>Extend dates</Button>
                <Button disabled={savingCompletion} onClick={() => setCompletedAt(today)}>
                  Mark complete
                </Button>
              </>
            )
          }
        >
          <strong>This project ended on {formatDay(span.end, true)}</strong> and is still open
          {staffed < total ? ` with ${formatFte(total - staffed)} FTE never filled` : ""}. Close it,
          or extend the dates to keep staffing it.
        </Banner>
      )}
      {project.completed_at && (
        <Banner
          actions={
            canWriteProjects && (
              <Button
                icon={RotateCcw}
                disabled={savingCompletion}
                onClick={() => setCompletedAt(null)}
              >
                Reopen
              </Button>
            )
          }
        >
          <strong>Marked complete on {formatDay(project.completed_at, true)}.</strong> Reopen it to
          keep staffing it.
        </Banner>
      )}

      {error && <p style={{ color: colors.danger, margin: "0 0 1rem" }}>{error}</p>}

      <Tabs
        ariaLabel="Project views"
        panels="project"
        value={tab}
        onChange={(value) => showTab(parseTab(value))}
        items={[
          { value: "staffing", label: "Staffing" },
          {
            value: "proposals",
            label: "Proposals",
            count: proposals.length > 0 ? proposals.length : undefined,
          },
        ]}
        style={{ marginBottom: "1.5rem" }}
      />

      <TabPanel group="project" value="staffing" active={tab === "staffing"}>
        <Columns
          main={lanes.map((lane) => (
            <StaffingLaneCard
              key={lane.key}
              lane={lane}
              title={lanes.length > 1 ? lane.label : "Staffing"}
              people={people}
              excludedTags={project.excluded_tags}
              today={today}
              onAssign={async (data) => {
                const created = await assignmentsApi.create({ ...data, project_id: project.id });
                setAssignments((current) => [...current, created]);
              }}
              onRemove={async (assignmentId) => {
                await assignmentsApi.delete(assignmentId);
                setAssignments((current) => current.filter((a) => a.id !== assignmentId));
              }}
              onSuggest={canRunOptimization ? () => setOptimizing(true) : undefined}
            />
          ))}
          side={
            <SidebarCard title="Timeline">
              <PhaseTimeline lanes={lanes} today={today} />
            </SidebarCard>
          }
        />
      </TabPanel>

      <TabPanel group="project" value="proposals" active={tab === "proposals"}>
        <Columns
          main={
            <>
              {!result && !reviewed && (
                <Card style={{ color: colors.muted }}>
                  {proposals.length > 0
                    ? "Review a saved proposal to compare it with the current staffing."
                    : canRunOptimization
                      ? "Run the optimizer to get staffing proposals for this project."
                      : "No staffing proposals for this project yet."}
                </Card>
              )}

              {result && (
                <section>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "flex-start",
                      gap: "1rem",
                      marginBottom: "0.75rem",
                    }}
                  >
                    <div>
                      <h2 style={{ margin: 0 }}>Optimization result</h2>
                      <p
                        style={{ margin: "0.25rem 0 0", fontSize: "0.88rem", color: colors.muted }}
                      >
                        Compared with current staffing:{" "}
                        <span style={{ color: colors.success }}>added</span> and{" "}
                        <span style={{ color: colors.danger }}>dropped</span> people per phase.
                      </p>
                    </div>
                    <IconButton
                      icon={X}
                      ariaLabel="Dismiss result"
                      onClick={() => setResult(null)}
                    />
                  </div>
                  {result.start_candidates.length > 0 && (
                    <StartCandidatesStrip
                      candidates={result.start_candidates}
                      chosen={result.best.start_date}
                      selected={selectedStart ?? result.best.start_date}
                      today={today}
                      onSelect={(start) =>
                        setSelectedStart(start === result.best.start_date ? null : start)
                      }
                    />
                  )}
                  {selectedStart && selectedTeam ? (
                    <ProposalCard
                      title="Team at selected start"
                      members={selectedTeam.members}
                      score={selectedTeam.optimization_score}
                      maxScore={selectedTeam.optimization_max_score}
                      coverage={selectedTeam.coverage}
                      fullyCovered={selectedTeam.fully_covered}
                      scoreNote={deltaVsBest(selectedTeam, result.best)}
                      people={people}
                      baseline={staffingBaseline(assignments, selectedTeam)}
                      phased={phased}
                      startDate={selectedTeam.start_date}
                      plannedStart={span?.start ?? null}
                      onApply={() => applyProposal(selectedTeam, `start-${selectedStart}`)}
                      onClose={() => setSelectedStart(null)}
                    />
                  ) : (
                    <>
                      <ProposalCard
                        title="Best team"
                        members={result.best.members}
                        score={result.best.optimization_score}
                        maxScore={result.best.optimization_max_score}
                        coverage={result.best.coverage}
                        fullyCovered={result.best.fully_covered}
                        people={people}
                        baseline={staffingBaseline(assignments, result.best)}
                        phased={phased}
                        startDate={result.best.start_date}
                        plannedStart={span?.start ?? null}
                        onApply={() => applyTeam(result.best.id)}
                      />
                      {/* With nobody qualified the pool is one empty team; lowering
                          the setting can't find more. */}
                      {resultRequest &&
                        result.best.members.length > 0 &&
                        result.alternatives.length < resultRequest.n_alternatives && (
                          <AlternativesShortfall
                            found={result.alternatives.length}
                            requested={resultRequest.n_alternatives}
                            minDifference={resultRequest.min_difference}
                          />
                        )}
                      {result.alternatives.length > 0 && (
                        <div style={{ marginTop: "0.75rem" }}>
                          <Button
                            variant="ghost"
                            icon={showAlternatives ? ChevronDown : ChevronRight}
                            onClick={() => setShowAlternatives(!showAlternatives)}
                          >
                            {showAlternatives
                              ? "Hide alternatives"
                              : `Show ${result.alternatives.length} alternative ${result.alternatives.length === 1 ? "team" : "teams"}`}
                          </Button>
                          {showAlternatives && (
                            <div
                              style={{
                                display: "flex",
                                flexDirection: "column",
                                gap: "1rem",
                                marginTop: "0.75rem",
                              }}
                            >
                              {result.alternatives.map((proposal, i) => (
                                <ProposalCard
                                  key={i}
                                  title={`Alternative ${i + 1}`}
                                  members={proposal.members}
                                  score={proposal.optimization_score}
                                  maxScore={proposal.optimization_max_score}
                                  coverage={proposal.coverage}
                                  fullyCovered={proposal.fully_covered}
                                  scoreNote={deltaVsBest(proposal, result.best)}
                                  people={people}
                                  baseline={staffingBaseline(assignments, proposal)}
                                  phased={phased}
                                  startDate={proposal.start_date}
                                  plannedStart={span?.start ?? null}
                                  onApply={() => applyProposal(proposal, `alternative-${i}`)}
                                />
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </>
                  )}
                </section>
              )}

              {reviewed && (
                <ProposalCard
                  title={`Proposal ${proposals.length - reviewIndex}`}
                  members={reviewed.members}
                  score={reviewed.optimization_score}
                  maxScore={reviewed.optimization_max_score}
                  coverage={reviewed.coverage}
                  fullyCovered={reviewed.fully_covered}
                  people={people}
                  baseline={staffingBaseline(assignments, reviewed)}
                  phased={phased}
                  startDate={reviewed.start_date}
                  plannedStart={span?.start ?? null}
                  onApply={() => applyTeam(reviewed.id)}
                  onDelete={
                    canDeleteTeams
                      ? async () => {
                          if (!confirm("Delete this proposal?")) return;
                          await deleteTeam(reviewed.id);
                          setReviewingId(null);
                        }
                      : undefined
                  }
                  onClose={() => setReviewingId(null)}
                />
              )}
            </>
          }
          side={
            <ProposalsCard
              proposals={proposals}
              people={people}
              assignments={assignments}
              totalFte={total}
              phased={phased}
              today={today}
              reviewingId={reviewingId}
              onReview={setReviewingId}
            />
          }
        />
      </TabPanel>

      {optimizing && (
        <OptimizationPanel
          project={project}
          onResult={(response, request) => {
            if (shownProjectId.current !== project.id) return;
            setResult(response);
            setResultRequest(request);
            setShowAlternatives(false);
            setSelectedStart(null);
            setSavedProposalIds({});
            fetchTeams();
            showTab("proposals");
          }}
          onClose={() => setOptimizing(false)}
        />
      )}

      {editing && (
        <ProjectForm
          project={project}
          skillOptions={skillOptions}
          tags={tags}
          onClose={() => setEditing(false)}
          onSave={async (draft) => {
            await saveProject(draft, project.id);
            setProject(await projectsApi.get(project.id));
            setEditing(false);
          }}
        />
      )}
    </div>
  );
}

function Banner({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  return (
    <Card
      style={{
        display: "flex",
        alignItems: "center",
        flexWrap: "wrap",
        gap: "1rem",
        marginBottom: "1.5rem",
        padding: "1rem 1.25rem",
      }}
    >
      <span
        aria-hidden
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          width: 40,
          height: 40,
          flexShrink: 0,
          borderRadius: "var(--radius)",
          background: colors.neutralBg,
          color: colors.muted,
        }}
      >
        <CalendarDays size={18} />
      </span>
      <p style={{ flex: "1 1 20rem", margin: 0, lineHeight: 1.5 }}>{children}</p>
      {actions && <div style={{ display: "flex", flexWrap: "wrap", gap: "0.6rem" }}>{actions}</div>}
    </Card>
  );
}

// The solver only returns teams that drop at least minDifference of every earlier team's
// picks, so a tight pool runs out before the requested count.
function AlternativesShortfall({
  found,
  requested,
  minDifference,
}: {
  found: number;
  requested: number;
  minDifference: number;
}) {
  return (
    <p style={{ margin: "0.75rem 0 0", fontSize: "0.88rem", color: colors.muted }}>
      Only {found} of {requested} alternatives differ by at least {minDifference}{" "}
      {minDifference === 1 ? "assignment" : "assignments"}.
      {minDifference > 1 && " Lower “Swap at least” in the optimization panel to see closer teams."}
    </p>
  );
}

function SidebarCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title}>
      <Card style={{ padding: "1.25rem 1.5rem" }}>
        <h2 style={{ margin: "0 0 1rem" }}>{title}</h2>
        {children}
      </Card>
    </section>
  );
}
