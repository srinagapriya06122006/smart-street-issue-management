from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from django.conf import settings
from .models import (
    Complaint, ComplaintHistory,
    STATUS_PENDING, STATUS_ESCALATED, STATUS_RESOLVED,
    LEVEL_ORDER,
)


def _serialize_complaint(c, request_level=None):
    data = {
        "id": c.id,
        "citizen_name": c.citizen_name,
        "title": c.title,
        "category": c.category,
        "description": c.description,
        "district": c.district,
        "area": c.area,
        "priority": c.priority,
        "current_level": c.current_level,
        "status": c.status,
        "created_at": c.created_at.isoformat(),
        "escalated_at": c.escalated_at.isoformat() if c.escalated_at else None,
        "escalation_reason": c.escalation_reason,
        "citizen_id": c.citizen_id,
        "is_editable": c.is_editable,
        # True only when complaint is currently active at the requested level
        "is_active_at_level": (request_level is None or c.current_level == request_level),
        "resolution_officer": c.resolution_officer,
        "image_proof": c.image_proof,
        "resolution_proof": c.resolution_proof,
        "citizen_accepted": c.citizen_accepted,
        "escalating_officer": c.escalating_officer,
    }
    return data


def _serialize_history(h):
    return {
        "from_level": h.from_level,
        "to_level": h.to_level,
        "action": h.action,
        "reason": h.reason,
        "timestamp": h.timestamp.isoformat(),
    }


# ---------------------------------------------------------------------------
# POST /api/complaints/submit/
# ---------------------------------------------------------------------------
@api_view(["POST"])
@permission_classes([AllowAny])
@csrf_exempt
def submit_complaint(request):
    citizen_name = (request.data.get("citizen_name") or "").strip()
    description = (request.data.get("description") or "").strip()
    citizen_id = request.data.get("citizen_id")
    title = (request.data.get("title") or "").strip() or None
    category = (request.data.get("category") or "").strip() or None
    district = (request.data.get("district") or "").strip() or None
    area = (request.data.get("area") or "").strip() or None
    priority = (request.data.get("priority") or "").strip() or None
    image_proof = request.data.get("image_proof") or None

    # Default District Logic
    if not district and citizen_id:
        from auth_app.models import User
        try:
            user = User.objects.get(id=citizen_id)
            if user.district:
                district = user.district
        except User.DoesNotExist:
            pass

    if not citizen_name or not description:
        return Response({"success": False, "error": "citizen_name and description are required."},
                        status=status.HTTP_400_BAD_REQUEST)

    complaint = Complaint.objects.create(
        citizen_name=citizen_name,
        title=title,
        category=category,
        description=description,
        district=district,
        area=area,
        priority=priority,
        image_proof=image_proof,
        citizen_id=citizen_id,
    )
    return Response({"success": True, "complaint": _serialize_complaint(complaint)},
                    status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------
# GET /api/complaints/list/?level=ward   (or ?level=all for every level)
# Visibility rule:
#   - current_level=X  → complaint is currently active at this level
#   - history from_level=X → complaint passed through this level (view-only)
# ---------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes([AllowAny])
def list_complaints(request):
    from django.db.models import Q
    from .escalation import run_auto_escalation
    try:
        run_auto_escalation()
    except Exception as exc:
        print(f"[auto-escalation] error: {exc}")

    level = (request.query_params.get("level") or "").strip().lower()
    citizen_id = request.query_params.get("citizen_id")

    if citizen_id:
        complaints = Complaint.objects.filter(citizen_id=citizen_id)
    elif level == "all":
        complaints = Complaint.objects.all()
    elif level in LEVEL_ORDER:
        # Show complaints currently at this level OR that passed through it
        complaints = Complaint.objects.filter(
            Q(current_level=level) |
            Q(history__from_level=level)
        ).distinct()
    else:
        return Response(
            {"success": False, "error": f"Invalid level. Must be one of {LEVEL_ORDER} or 'all'."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    sla_minutes = getattr(settings, "COMPLAINT_SLA_MINUTES", 5)
    return Response({
        "success": True,
        "sla_ms": sla_minutes * 60 * 1000,
        "complaints": [_serialize_complaint(c, level if level != "all" else None) for c in complaints]
    })


# ---------------------------------------------------------------------------
# GET /api/complaints/<id>/
# ---------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes([AllowAny])
def get_complaint(request, complaint_id):
    try:
        c = Complaint.objects.get(id=complaint_id)
    except Complaint.DoesNotExist:
        return Response({"success": False, "error": "Complaint not found."}, status=status.HTTP_404_NOT_FOUND)

    sla_minutes = getattr(settings, "COMPLAINT_SLA_MINUTES", 5)
    return Response({
        "success": True,
        "sla_ms": sla_minutes * 60 * 1000,
        "complaint": _serialize_complaint(c),
        "history": [_serialize_history(h) for h in c.history.all()],
    })


# ---------------------------------------------------------------------------
# DELETE /api/complaints/<id>/delete/
# ---------------------------------------------------------------------------
@api_view(["DELETE"])
@permission_classes([AllowAny])
@csrf_exempt
def delete_complaint(request, complaint_id):
    try:
        c = Complaint.objects.get(id=complaint_id)
    except Complaint.DoesNotExist:
        return Response({"success": False, "error": "Complaint not found."}, status=status.HTTP_404_NOT_FOUND)

    c.delete()
    return Response({"success": True, "message": "Complaint deleted successfully."})


# ---------------------------------------------------------------------------
# PUT /api/complaints/<id>/edit/
# ---------------------------------------------------------------------------
@api_view(["PUT"])
@permission_classes([AllowAny])
@csrf_exempt
def edit_complaint(request, complaint_id):
    try:
        c = Complaint.objects.get(id=complaint_id)
    except Complaint.DoesNotExist:
        return Response({"success": False, "error": "Complaint not found."}, status=status.HTTP_404_NOT_FOUND)

    if not c.is_editable:
        return Response({"success": False, "error": "Complaint cannot be edited after escalation or resolution."},
                        status=status.HTTP_403_FORBIDDEN)

    description = (request.data.get("description") or "").strip()
    if not description:
        return Response({"success": False, "error": "description is required."}, status=status.HTTP_400_BAD_REQUEST)

    c.description = description
    c.save(update_fields=["description"])
    return Response({"success": True, "complaint": _serialize_complaint(c)})


# ---------------------------------------------------------------------------
# POST /api/complaints/<id>/escalate/   (manual emergency escalation)
# ---------------------------------------------------------------------------
@api_view(["POST"])
@permission_classes([AllowAny])
@csrf_exempt
def manual_escalate(request, complaint_id):
    try:
        c = Complaint.objects.get(id=complaint_id)
    except Complaint.DoesNotExist:
        return Response({"success": False, "error": "Complaint not found."}, status=status.HTTP_404_NOT_FOUND)

    if c.status == STATUS_RESOLVED:
        return Response({"success": False, "error": "Resolved complaints cannot be escalated."},
                        status=status.HTTP_400_BAD_REQUEST)

    if c.next_level is None:
        return Response({"success": False, "error": "Complaint is already at the final level (State). Cannot escalate further."},
                        status=status.HTTP_400_BAD_REQUEST)

    reason = (request.data.get("reason") or "").strip()
    officer_name = (request.data.get("officer_name") or "Authority").strip()
    
    if len(reason) < 10:
        return Response({"success": False, "error": "Escalation reason must be at least 10 characters."},
                        status=status.HTTP_400_BAD_REQUEST)

    from_level = c.current_level
    to_level = c.next_level
    now = timezone.now()

    c.current_level = to_level
    c.status = STATUS_ESCALATED
    c.escalated_at = now
    c.escalation_reason = reason
    c.escalating_officer = officer_name
    c.save(update_fields=["current_level", "status", "escalated_at", "escalation_reason", "escalating_officer"])

    ComplaintHistory.objects.create(
        complaint=c,
        from_level=from_level,
        to_level=to_level,
        action=ComplaintHistory.ACTION_MANUAL,
        reason=reason,
        timestamp=now,
    )

    return Response({"success": True, "complaint": _serialize_complaint(c)})


# ---------------------------------------------------------------------------
# POST /api/complaints/<id>/resolve/
# ---------------------------------------------------------------------------
@api_view(["POST"])
@permission_classes([AllowAny])
@csrf_exempt
def resolve_complaint(request, complaint_id):
    try:
        c = Complaint.objects.get(id=complaint_id)
    except Complaint.DoesNotExist:
        return Response({"success": False, "error": "Complaint not found."}, status=status.HTTP_404_NOT_FOUND)

    if c.status == STATUS_RESOLVED:
        return Response({"success": False, "error": "Complaint is already resolved."}, status=status.HTTP_400_BAD_REQUEST)

    officer_name = (request.data.get("officer_name") or "").strip()
    officer_id = (request.data.get("officer_id") or "").strip()
    proof = (request.data.get("proof") or "").strip()

    if not officer_name or not officer_id or not proof:
        return Response({"success": False, "error": "Officer name, ID, and proof image are required for resolution."},
                        status=status.HTTP_400_BAD_REQUEST)

    ComplaintHistory.objects.create(
        complaint=c,
        from_level=c.current_level,
        to_level=None,
        action=ComplaintHistory.ACTION_RESOLVED,
        reason=f"Resolved by {officer_name} (ID: {officer_id}).",
        timestamp=timezone.now(),
    )

    c.status = STATUS_RESOLVED
    c.resolution_officer = officer_name
    c.resolution_proof = proof
    c.citizen_accepted = False 
    c.save(update_fields=["status", "resolution_officer", "resolution_proof", "citizen_accepted"])

    return Response({"success": True, "complaint": _serialize_complaint(c)})


# ---------------------------------------------------------------------------
# POST /api/complaints/<id>/accept/ (citizen accept resolution)
# ---------------------------------------------------------------------------
@api_view(["POST"])
@permission_classes([AllowAny])
@csrf_exempt
def accept_resolution(request, complaint_id):
    try:
        c = Complaint.objects.get(id=complaint_id)
    except Complaint.DoesNotExist:
        return Response({"success": False, "error": "Complaint not found."}, status=status.HTTP_404_NOT_FOUND)

    if c.status != STATUS_RESOLVED:
        return Response({"success": False, "error": "Only resolved complaints can be accepted."}, status=status.HTTP_400_BAD_REQUEST)

    c.citizen_accepted = True
    c.save(update_fields=["citizen_accepted"])

    ComplaintHistory.objects.create(
        complaint=c,
        from_level=c.current_level,
        to_level=None,
        action="citizen_accepted",
        reason="Citizen accepted the resolution.",
        timestamp=timezone.now(),
    )

    return Response({"success": True, "complaint": _serialize_complaint(c)})


# ---------------------------------------------------------------------------
# GET /api/complaints/dashboard/
# ---------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes([AllowAny])
def dashboard_stats(request):
    from auth_app.models import User
    from .escalation import run_auto_escalation
    try:
        run_auto_escalation()
    except Exception as exc:
        print(f"[auto-escalation] error: {exc}")

    sla_minutes = getattr(settings, "COMPLAINT_SLA_MINUTES", 10)
    total = Complaint.objects.count()
    pending = Complaint.objects.filter(status=STATUS_PENDING).count()
    escalated = Complaint.objects.filter(status=STATUS_ESCALATED).count()
    resolved = Complaint.objects.filter(status=STATUS_RESOLVED).count()
    in_progress = total - resolved

    total_citizens = User.objects.filter(role=User.ROLE_CITIZEN).count()
    total_authorities = User.objects.filter(role=User.ROLE_AUTHORITY).count()

    return Response({
        "success": True,
        "sla_minutes": sla_minutes,
        "sla_ms": sla_minutes * 60 * 1000,
        "stats": {
            "total": total,
            "pending": pending,
            "in_progress": in_progress,
            "escalated": escalated,
            "resolved": resolved,
            "total_citizens": total_citizens,
            "total_authorities": total_authorities,
        }
    })


# ---------------------------------------------------------------------------
# GET /api/complaints/images/
# ---------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes([AllowAny])
def get_complaint_images(request):
    """
    Generic endpoint to serve complaint images
    """
    complaint_id = request.query_params.get("complaint_id")
    
    if complaint_id:
        try:
            complaint = Complaint.objects.get(id=complaint_id)
            return Response({
                "success": True,
                "image_proof": complaint.image_proof,
                "resolution_proof": complaint.resolution_proof
            })
        except Complaint.DoesNotExist:
            return Response({"success": False, "error": "Complaint not found"}, status=404)
    
    return Response({"success": True, "message": "Images endpoint available"})


# ---------------------------------------------------------------------------
# POST /api/complaints/feedback/submit/
# GET  /api/complaints/feedback/list/
# ---------------------------------------------------------------------------
from .models import Feedback

@api_view(["POST"])
@permission_classes([AllowAny])
@csrf_exempt
def submit_feedback(request):
    complaint_id  = (request.data.get("complaint_id") or "").strip()
    citizen_name  = (request.data.get("citizen_name") or "").strip()
    rating        = request.data.get("rating")
    message       = (request.data.get("message") or request.data.get("feedbackText") or "").strip()
    category      = (request.data.get("category") or "").strip() or None
    resolved_by   = (request.data.get("resolved_by") or "").strip() or None
    feedback_date = (request.data.get("feedback_date") or request.data.get("feedbackDate") or "").strip() or None

    if not complaint_id or not citizen_name or not message:
        return Response({"success": False, "error": "complaint_id, citizen_name and message are required."},
                        status=status.HTTP_400_BAD_REQUEST)
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        rating = 0

    fb = Feedback.objects.create(
        complaint_id=complaint_id,
        citizen_name=citizen_name,
        rating=rating,
        message=message,
        category=category,
        resolved_by=resolved_by,
        feedback_date=feedback_date,
    )
    return Response({"success": True, "id": fb.id}, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([AllowAny])
def list_feedbacks(request):
    try:
        feedbacks = Feedback.objects.all()
        data = [{
            "id": f.id,
            "complaint_id": f.complaint_id,
            "citizen_name": f.citizen_name,
            "rating": f.rating,
            "message": f.message,
            "category": f.category or "--",
            "resolved_by": f.resolved_by or "--",
            "feedback_date": f.feedback_date or "",
            "created_at": f.created_at.strftime("%d/%m/%Y") if f.created_at else "",
        } for f in feedbacks]
        return Response({"success": True, "feedbacks": data})
    except Exception as e:
        return Response({"success": False, "error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


def _local_chatbot_fallback(message: str, stats: dict) -> str:
    """Smart rule-based fallback when Gemini API is unavailable."""
    q = message.lower().strip()
    if q in ("hi", "hello", "hey", "hii", "hi!", "hello!") or q.startswith(("hi ", "hello ", "hey ")):
        return (
            f"Hello! Welcome to Civix. Currently there are {stats['total']} total complaints "
            f"({stats['pending']} pending, {stats['escalated']} escalated, {stats['resolved']} resolved). "
            "How can I help you today?"
        )
    if any(k in q for k in ("stat", "count", "how many", "total", "summary", "live")):
        return (
            f"Live Civix Stats: {stats['total']} total complaints — "
            f"{stats['pending']} pending, {stats['escalated']} escalated, and {stats['resolved']} resolved."
        )
    if any(k in q for k in ("ward", "municipality", "district", "state", "level", "tier", "hierarchy")):
        return (
            "Civix uses a 4-tier authority hierarchy: Ward -> Municipality -> District -> State. "
            "District authorities handle complaints escalated from Municipality level or high-priority district issues, "
            "and unresolved District issues escalate to the State level."
        )
    if any(k in q for k in ("sla", "deadline", "time", "escalat")):
        return (
            "Civix enforces strict SLAs: if a complaint is not resolved within the SLA window, "
            "it automatically escalates through 4 tiers: Ward -> Municipality -> District -> State."
        )
    if any(k in q for k in ("register", "submit", "file", "report", "new complaint")):
        return (
            "To report a street issue: log in to your Citizen Dashboard, click 'New Complaint', "
            "choose the category, priority, district/area, attach photo proof if available, and submit."
        )
    if any(k in q for k in ("track", "status", "progress", "where")):
        return (
            "You can track any complaint in real time from your Citizen Dashboard under 'My Complaints' "
            "or via 'Track Complaint' using its complaint ID."
        )
    if any(k in q for k in ("feedback", "rate", "rating", "accept", "resolve")):
        return (
            "Once an authority uploads resolution proof, you can accept the resolution from your dashboard "
            "and submit a 1–5 star feedback rating."
        )
    if any(k in q for k in ("login", "sign in", "account", "password", "google")):
        return (
            "You can sign in using your registered email and password, or click 'Create account' to register "
            "as a Citizen or Authority."
        )
    return (
        "I'm the Civix AI Assistant! Ask me about filing a street issue, tracking status, "
        "the 4-tier hierarchy (Ward -> Municipality -> District -> State), SLA escalation, or live stats."
    )


@api_view(["POST"])
def chatbot_api(request):
    """AI Assistant endpoint powered by Google Gemini with live DB context and smart fallback."""
    import json
    import os
    import urllib.request

    data = request.data or {}
    message = (data.get("message") or "").strip()
    if not message:
        return Response({"success": False, "error": "Message is required"}, status=status.HTTP_400_BAD_REQUEST)

    history = data.get("history") or []
    user_info = data.get("user") or {}

    stats = {
        "total": Complaint.objects.count(),
        "pending": Complaint.objects.filter(status=STATUS_PENDING).count(),
        "escalated": Complaint.objects.filter(status=STATUS_ESCALATED).count(),
        "resolved": Complaint.objects.filter(status=STATUS_RESOLVED).count(),
    }

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        system_prompt = (
            "You are the Civix AI Assistant for the Smart Street Issue Management System. "
            "Be concise, helpful, and friendly (2-4 sentences max unless steps are asked). "
            "System workflow: Citizens register/login (or use Google Sign-In) and submit street issues with category, "
            "priority, district/area, and optional photo proof. Authorities resolve issues across 4 escalating tiers: "
            "Ward -> Municipality -> District -> State. Unresolved complaints auto-escalate when the SLA expires. "
            f"Live database stats: {stats['total']} total complaints ({stats['pending']} pending, "
            f"{stats['escalated']} escalated, {stats['resolved']} resolved). "
            f"Current user: {user_info.get('name', 'Guest')} (role: {user_info.get('role', 'visitor')})."
        )

        contents = []
        for item in history[-6:]:
            role = "model" if item.get("role") == "bot" else "user"
            text = (item.get("text") or "").strip()
            if text:
                contents.append({"role": role, "parts": [{"text": text}]})
        contents.append({"role": "user", "parts": [{"text": message}]})

        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.6, "maxOutputTokens": 300},
        }

        models_to_try = ("gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-flash-latest")
        for model_name in models_to_try:
            if api_key.startswith("AIza"):
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
                headers = {"Content-Type": "application/json"}
            else:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
                headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}

            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                )
                with urllib.request.urlopen(req, timeout=12) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                reply = (
                    body.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                if reply:
                    return Response({"success": True, "reply": reply, "source": "gemini", "model": model_name})
            except Exception as e:
                print(f"[chatbot_api] {model_name} failed: {e}")

    return Response({
        "success": True,
        "reply": _local_chatbot_fallback(message, stats),
        "source": "fallback",
    })
