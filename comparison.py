from pathlib import Path
from math import sqrt

from rich import print
from classes import PlanNode, PlanResult
from collections import defaultdict, Counter


# I want to print out the statistics for each test_recursive_schema
# So the idea would be to print the depth of the tree
# how many tables are scanned, what scan was used.
# How many joins are there and what joins were used
# What are the number of estimated costs and what is the estimated cardinality
# Ok so that is done, now I want to create comparisons between scans
# and comparisons between joins, the id for each should be the relations they work on
# Hmmm the difference rate, could potentially be a weighted sum of the above differences.

class Comparator:
    def __init__(
        self, postgres_plan: PlanNode | PlanResult, ai_plan: PlanNode | PlanResult
    ):
        self.post_gres_plan = (
            postgres_plan.plan if hasattr(postgres_plan, "plan") else postgres_plan
        )
        self.ai_plan = ai_plan.plan if hasattr(ai_plan, "plan") else ai_plan

    def _profile_plan(self, data: PlanNode) -> dict:
        report = {}

        report["tree_depth"] = self.get_tree_depth(data)
        report["operator_counts"] = self.get_operator_counts(data)
        report["total_node_count"] = sum(report["operator_counts"].values())
        report["total_cost"] = self.get_cost_summary(data).get("costs")
        report["rows_at_end"] = self.get_cost_summary(data).get("rows")

        return report

    def _find_node(
        self, match_fn, data: PlanNode, results: list[PlanNode] | None = None
    ) -> list[PlanNode]:
        """
        So the idea behind this private function, is to be able to pass a function as predicate
        then you pass in the full query plan and it would return you the list of nodes
        that fulfilled your predicate
        """

        if results is None:
            results = []

        if match_fn(data):
            results.append(data)

        for child in data.children:
            results = self._find_node(match_fn, child, results)

        return results

    def get_tree_depth(self, data: PlanNode) -> int:
        max_depth: int = 0

        for child in data.children:
            child_depth = self.get_tree_depth(child)
            max_depth = max(child_depth, max_depth)

        return max_depth + 1

    def get_operator_counts(self, data: PlanNode, scans: list | None = None) -> dict:

        if scans is None:
            scans = []

        for child in data.children:
            self.get_operator_counts(child, scans)

        # if re.search(r"scan", data.node_type.lower()):
        scans.append(data.node_type)

        summary = Counter(scans)
        return dict(summary)

    def get_cost_summary(self, data: PlanNode) -> dict:
        cost_summary = {}

        cost_summary["costs"] = data.cost
        cost_summary["rows"] = data.rows

        return cost_summary

    def get_compare_table_scans(self) -> dict:
        """
        My idea behind this function is to use _find_node to find all the leaf nodes then
        we can compare if for each relation the same scan is used, and return match and not match.
        The data strucuture returned is a dictionary with keys of the relations, where the values are MATCHED or NOT MATCHED,
        with the difference and similarities stored. hmmm maybe as another dictionary? So 2nd level key will be status with the
        second key being the data that it compared.
        """
        compare_table_scans = defaultdict(dict)

        # Interestingly, all scan nodes, have a relation name, so having  a relation name is equivalent
        # to having a
        ai_leafnodes = self._find_node(
            match_fn=lambda n: n.relation_name is not None, data=self.ai_plan
        )
        postgres_leafnodes = self._find_node(
            match_fn=lambda n: n.relation_name is not None, data=self.post_gres_plan
        )

        for postgres_child in postgres_leafnodes:
            entry = compare_table_scans[postgres_child.relation_name]
            entry["postgres_scan"] = postgres_child.node_type
            entry["postgres_index"] = postgres_child.index_name
            entry["postgres_condition"] = postgres_child.condition

        for ai_child in ai_leafnodes:
            entry = compare_table_scans[ai_child.relation_name]
            entry["ai_scan"] = ai_child.node_type
            entry["ai_index"] = ai_child.index_name
            entry["ai_condition"] = ai_child.condition

        for keys, values in compare_table_scans.items():
            ai_scan = values.get("ai_scan")
            postgres_scan = values.get("postgres_scan")

            if ai_scan is not None and ai_scan == postgres_scan:
                compare_table_scans[keys]["status"] = "MATCHED"
            else:
                compare_table_scans[keys]["status"] = "NOT_MATCHED"

        # print(ai_leafnodes)
        # print(postgres_leafnodes)

        return compare_table_scans

    def _get_tables_subtree(self, data: PlanNode) -> frozenset:
        """
        Get the Join Signature of a particular join node
        """

        results = self._find_node(lambda n: n.relation_name is not None, data)

        # print(results)

        return frozenset(n.relation_name for n in results)

    def get_compare_join_scans(self) -> dict:
        """
        This is similar to the leaf node comparison, just that we have to look at the children to build an identity of each join.
        It will output 3 different strings for the status key, MATCHED means everything is the same, the same child tables, the same node type for the join and the score is 1.

        MATCHED_ON_JOIN_ORDER_BUT_NOT_ON_NODE_TYPE is when the join order is the same, but one query plan have used merge join instead of hash join, so we set  a score 0.75

        NOT_MATCHED is just everything is not the same.
        """
        compare_join_scans = defaultdict(dict)

        ai_join_nodes = self._find_node(
            match_fn=lambda n: n.join_type is not None, data=self.ai_plan
        )
        postgres_join_nodes = self._find_node(
            match_fn=lambda n: n.join_type is not None, data=self.post_gres_plan
        )

        # I need to find for each join node what relation is it working on, wait a minute, this may not make sense since
        # the order in which the join acts on is also impt, since (orders, customer, regions) is different from
        # (customer, regions, orders) how do i even compare them?

        for postgres_child in postgres_join_nodes:
            if len(postgres_child.children) >= 2:
                join_signature = frozenset(
                    [
                        self._get_tables_subtree(postgres_child.children[0]),
                        self._get_tables_subtree(postgres_child.children[1]),
                    ]
                )
                entry = compare_join_scans[join_signature]
                entry["postgres_join"] = postgres_child.node_type
                entry["postgres_join_condition"] = postgres_child.condition
                entry["postgres_join_type"] = postgres_child.join_type
                # entry["postgres_index"] = postgres_child.index_name

        for ai_child in ai_join_nodes:
            if len(ai_child.children) >= 2:
                join_signature = frozenset(
                    [
                        self._get_tables_subtree(ai_child.children[0]),
                        self._get_tables_subtree(ai_child.children[1]),
                    ]
                )
                entry = compare_join_scans[join_signature]
                entry["ai_join"] = ai_child.node_type
                entry["ai_join_condition"] = ai_child.condition
                entry["ai_join_type"] = ai_child.join_type
                # entry["ai_index"] = ai_child.index_name

        for keys, values in compare_join_scans.items():
            ai_scan = values.get("ai_join")
            postgres_scan = values.get("postgres_join")

            if ai_scan is not None and postgres_scan is not None:
                # Both plans executed this join!
                if ai_scan == postgres_scan:
                    compare_join_scans[keys]["status"] = "MATCHED"
                    compare_join_scans[keys]["score"] = 1.0
                else:
                    compare_join_scans[keys]["status"] = (
                        "MATCHED_ON_JOIN_ORDER_BUT_NOT_ON_NODE_TYPE"
                    )
                    compare_join_scans[keys]["score"] = 0.75
            else:
                # Only one plan executed this join (join order mismatch)
                compare_join_scans[keys]["status"] = "NOT_MATCHED"
                compare_join_scans[keys]["score"] = 0.0

        #
        # print(ai_leafnodes)
        # print(postgres_leafnodes)
        #
        # print(compare_join_scans)
        return compare_join_scans

    def get_report(self) -> dict:

        report = {
            "postgres_query_plan": self._profile_plan(self.post_gres_plan),
            "ai_query_plan": self._profile_plan(self.ai_plan),
        }

        return report

    def get_diff_score(
        self,
        weights_total_nodes: float = 0.2,
        weights_tree_depth: float = 0.2,
        weights_leaf_node_diff: float = 0.3,
        weight_join_node_diff: float = 0.3,
    ) -> dict:
        """
        This function will take the data from the other previous reports and give back a normalized score from 0 to 1 on how
        different the queries are. With 0 being absolutely similar and 1 being absolutely different.

        How we look at whether a query is different is based on 3 things.

        1. The normalized Hamming Distance between the leaf nodes of the 2 queries.

        Assumptions: AI will always give the correct number of scans for each query.

        2. The Jaccard Similarity between all Join Nodes. The reason why we use this is because its possible that
        the 2 queries will not choose the exact same join order which would lead to nodes that neither query posses

        3. Lastly is the depth of the tree, to ensure the number being given is normalized to a data between 0 and 1, we find the absolute difference
        between the two query plans and divide it by the bigger query plan.
        This also applies to the number of nodes.

        4. As discussed, we decided on using weights to give more importance to leaf and join node difference comapred to total number of nodes and
        depth of the tree.
        """
        report = self.get_compare_table_scans()

        Hamming_distance_leaf_nodes = sum(
            [1.0 for i in report if report[i].get("status") == "NOT_MATCHED"]
        ) / sum([1.0 for i in report if report[i].get("status") is not None])

        # print(f"Hamming_distance_leaf_nodes is {Hamming_distance_leaf_nodes}")

        join_scans = self.get_compare_join_scans()

        # print(join_scans)
        if len(join_scans) > 0:
            Jaccard_similarity_join_nodes = sum(
                [join_scans[i].get("score") for i in join_scans]
            ) / sum([1.0 for i in join_scans])

            Jaccard_Distance = 1.0 - Jaccard_similarity_join_nodes

            # print(f"Jaccard Distance is {Jaccard_Distance}")
        else:
            Jaccard_Distance = 0

        # euclidean distance for each dimensions

        pg_profile = self._profile_plan(self.post_gres_plan)
        ai_profile = self._profile_plan(self.ai_plan)

        pg_depth = pg_profile["tree_depth"]
        ai_depth = ai_profile["tree_depth"]
        pg_nodes = pg_profile["total_node_count"]
        ai_nodes = ai_profile["total_node_count"]

        d_shape = abs(pg_depth - ai_depth) / max(pg_depth, ai_depth)

        d_count = abs(pg_nodes - ai_nodes) / max(pg_nodes, ai_nodes)

        composite_score = (
            weights_leaf_node_diff * Hamming_distance_leaf_nodes
            + weight_join_node_diff * Jaccard_Distance
            + weights_tree_depth * d_shape
            + weights_total_nodes * d_count
        )
        return {
            "composite_diff_score": composite_score,
            "scan_diff": Hamming_distance_leaf_nodes,
            "join_diff": Jaccard_Distance,
            "depth_diff": d_shape,
            "node_count_diff": d_count,
        }


if __name__ == "__main__":
    cache_plans_folder = Path("cache_plans")
    ai_query_plan_cache = cache_plans_folder / "ai_query_plan_cache.json"
    postgres_query_plan_cache = cache_plans_folder / "postgres_query_plan_cache.json"
    # ai_query_plan_cache = cache_plans_folder / "complicated_ai_query_plan_cache.json"
    # postgres_query_plan_cache = (
    #     cache_plans_folder / "complicated_postgres_query_plan_cache.json"
    # )

    ai_data = PlanNode.model_validate_json(
        ai_query_plan_cache.read_text(encoding="utf-8")
    )
    postgres_data = PlanNode.model_validate_json(
        postgres_query_plan_cache.read_text(encoding="utf-8")
    )

    # print(ai_data.model_dump_json(indent=2))
    # print(postgres_data.model_dump_json(indent=2))

    comparison = Comparator(postgres_data, ai_data)

    # This is MACRO Summary, contains for both plans the tree depth, the operator counts, how many nodes in the tree, the total estimated costs and cardinality
    report = comparison.get_report()
    print(report)

    # This is whether the leaf nodes matches or not
    leaf_nodes_report = comparison.get_compare_table_scans()

    print(leaf_nodes_report)

    # This is whether the join nodes matches or not based on which relations they are operating on.
    join_nodes_report = comparison.get_compare_join_scans()

    print(join_nodes_report)
    #
    diff_score = comparison.get_diff_score()
    #
    print(diff_score)
