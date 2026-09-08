import uuid
from typing import Dict, List, Optional
from ..contracts import KnowledgeNode, KnowledgeEdge

class KnowledgeGraphManager:
    def __init__(self):
        # Isolation: _nodes[workspace_id][node_id]
        self._nodes: Dict[str, Dict[str, KnowledgeNode]] = {}
        # Isolation: _edges[workspace_id][edge_id]
        self._edges: Dict[str, Dict[str, KnowledgeEdge]] = {}

    def _ensure_workspace(self, workspace_id: str):
        if workspace_id not in self._nodes:
            self._nodes[workspace_id] = {}
        if workspace_id not in self._edges:
            self._edges[workspace_id] = {}

    def add_node(self, workspace_id: str, name: str, category: str, attributes: Optional[Dict] = None) -> KnowledgeNode:
        self._ensure_workspace(workspace_id)
        n_id = f"node_{uuid.uuid4().hex[:8]}"
        from types import MappingProxyType
        safe_attrs = MappingProxyType(attributes.copy() if attributes else {})
        node = KnowledgeNode(node_id=n_id, workspace_id=workspace_id, name=name, category=category, attributes=safe_attrs)
        self._nodes[workspace_id][n_id] = node
        return node

    def add_edge(self, workspace_id: str, source_id: str, target_id: str, relation_type: str, weight: float = 1.0) -> KnowledgeEdge:
        self._ensure_workspace(workspace_id)
        
        # Verify isolation: source and target must exist in the SAME workspace
        if source_id not in self._nodes[workspace_id] or target_id not in self._nodes[workspace_id]:
            raise ValueError(f"Cross-workspace contamination or unknown node detected. Both nodes must exist in workspace {workspace_id}")
            
        e_id = f"edge_{uuid.uuid4().hex[:8]}"
        edge = KnowledgeEdge(
            edge_id=e_id, 
            workspace_id=workspace_id, 
            source_node_id=source_id, 
            target_node_id=target_id, 
            relation_type=relation_type,
            weight=weight
        )
        self._edges[workspace_id][e_id] = edge
        return edge

    def get_nodes(self, workspace_id: str) -> List[KnowledgeNode]:
        if workspace_id not in self._nodes:
            return []
        return list(self._nodes[workspace_id].values())

    def get_edges(self, workspace_id: str) -> List[KnowledgeEdge]:
        if workspace_id not in self._edges:
            return []
        return list(self._edges[workspace_id].values())
