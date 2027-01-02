import { useQuery } from "@tanstack/react-query";
import { getSummary, listQuestions, listWorkflows } from "./api";

export const useQuestions = () =>
  useQuery({ queryKey: ["questions"], queryFn: listQuestions, refetchInterval: 5000 });

export const useWorkflows = () => useQuery({ queryKey: ["workflows"], queryFn: listWorkflows });

export const useSummary = (workflow = "") =>
  useQuery({
    queryKey: ["summary", workflow],
    queryFn: () => getSummary(workflow),
    refetchInterval: 5000,
  });
