from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Account, KYCApplication
from .models import FaceConsent, FaceEnrollment, FaceFrame, FaceSession
from accounts.utils import hit
from backoffice.audit import log as audit_log
from . import service as fa
from django.conf import settings



User = get_user_model()
PENDING_TTL = 600
COPY = {
    "signup": {"title": "Set up face check", "sub": "Protects your account and your money",
               "step3": "We keep a secure face template so we can recognise you later"},
    "upgrade": {"title": "Confirm your identity", "sub": "Needed to unlock higher limits",
                "step3": "A team member compares your photos with your ID"},
    "login": {"title": "Confirm it is you", "sub": "One extra step to sign in",
              "step3": "We match your face with the one on your account"},
    "ip_change": {"title": "New network detected", "sub": "Let us check it is really you",
                  "step3": "We match your face with the one on your account"},
    "password_reset": {"title": "Reset your password", "sub": "Confirm it is you first",
                       "step3": "We match your face with the one on your account"},
    "phone_change": {"title": "Change your phone number", "sub": "Confirm it is you first",
                     "step3": "We match your face with the one on your account"},
    "recovery": {"title": "Recover your account", "sub": "We need to be sure it is you",
                 "step3": "A team member reviews your photos before access returns"},
}


def _actor(request):
    if request.user.is_authenticated:
        return request.user, None
    p = request.session.get("face_pending")
    if p and timezone.now().timestamp() - p["ts"] < PENDING_TTL:
        return User.objects.filter(pk=p["uid"], is_active=True).first(), p
    return None, None


def begin(request, purpose=None):
    user, pending = _actor(request)
    if not user:
        return redirect("accounts:login")
    if pending:
        purpose = pending["purpose"]
    else:
        purpose = purpose or ("upgrade" if FaceEnrollment.objects.filter(user=user).exists() else "signup")
    if purpose not in ("signup", "upgrade") and not pending:
        raise PermissionDenied
    if request.method == "GET" and not pending and not request.GET.get("again"):
        done = FaceSession.objects.filter(user=user, purpose=purpose).exclude(
            status__in=("capturing", "expired", "failed")).exists()
        if done or (purpose == "signup" and FaceEnrollment.objects.filter(user=user).exists()):
            return redirect("face_auth:status")           # no second consent screen for a check you already did
    if request.method == "POST":
        if not request.POST.get("consent"):
            messages.error(request, "Please agree so we can check your face.")
        else:
            FaceConsent.objects.get_or_create(user=user, version=settings.FACE_CONSENT_VERSION)
            try:
                s, nonce = fa.start(user, purpose)
            except ValidationError as e:
                messages.error(request, e.messages[0])
            else:
                request.session["face"] = {"id": s.pk, "nonce": nonce}
                return redirect("face_auth:capture")
    return render(request, "face_auth/start.html", {"purpose": purpose, "copy": COPY.get(purpose, COPY["upgrade"])})


def capture(request):
    user, _ = _actor(request)
    s = request.session.get("face") or {}
    sess = user and FaceSession.objects.filter(pk=s.get("id"), user=user, status="capturing",
                                               expires_at__gt=timezone.now()).first()
    if not sess:
        messages.error(request, "Start a new face check.")
        return redirect("accounts:login" if not user else "face_auth:begin")
    return render(request, "face_auth/capture.html", {"labels": sess.prompt_labels()})


@require_POST
def frame(request):
    user, _ = _actor(request)
    s = request.session.get("face") or {}
    f = request.FILES.get("image")
    if not user:
        return JsonResponse({"error": "Not allowed."}, status=403)
    if hit(f"face:{user.pk}", 40, 3600):
        return JsonResponse({"error": "Too many attempts. Try again later."}, status=429)
    try:
        if not s or f is None:
            raise ValidationError("Start a new face check.")
        burst = [b.read(300 * 1024 + 1) for b in request.FILES.getlist("burst")[:9]]
        done = fa.add_frame(user, s["id"], s["nonce"], int(request.POST.get("step", "-1")), f.read(700 * 1024), burst=burst)
    except (ValidationError, ValueError) as e:
        return JsonResponse({"error": e.messages[0] if isinstance(e, ValidationError) else "Bad request."}, status=400)
    except (PermissionDenied, FaceSession.DoesNotExist):
        return JsonResponse({"error": "Not allowed."}, status=403)
    return JsonResponse({"ok": True, "done": done, "next": reverse("face_auth:result")})


def result(request):
    user, pending = _actor(request)
    s = request.session.get("face") or {}
    sess = user and FaceSession.objects.filter(pk=s.get("id"), user=user).first()
    if not sess:
        return redirect("accounts:login")
    if sess.status == "passed" and pending and fa.consume(user, sess.purpose):
        login(request, user, backend=pending["backend"])
        request.session.pop("face_pending", None)
        request.session.pop("face", None)
        return redirect("accounts:home")
    return render(request, "face_auth/result.html", {"session": sess})
    
    
def _staff(user):
    if not (user.is_active and user.is_staff and user.has_perm("face_auth.review_facesession")):
        raise PermissionDenied


@login_required
def queue(request):
    _staff(request.user)
    checks = FaceSession.objects.filter(status="review").select_related("user").order_by("created_at")[:100]
    return render(request, "face_auth/queue.html", {"checks": checks})


@login_required
def review(request, pk):
    _staff(request.user)
    s = get_object_or_404(FaceSession.objects.select_related("user"), pk=pk)
    if request.method == "POST":
        try:
            fa.decide(s.pk, request.user, request.POST.get("decision", ""), request.POST.get("reason", ""))
        except ValidationError as e:
            messages.error(request, e.messages[0])
        except PermissionDenied as e:
            messages.error(request, str(e) or "Not allowed.")
        else:
            messages.success(request, "Decision saved.")
            return redirect("face_auth:queue")
        return redirect("face_auth:review", pk=s.pk)
    doc = (KYCApplication.objects.filter(user=s.user).exclude(identity_document="")
           .order_by("-submitted_at").first())
    return render(request, "face_auth/review.html", {
        "check": s, "frames": s.frames.all(), "labels": s.prompt_labels(), "doc": doc,
        "can_decide": s.status == "review" and s.user_id != request.user.pk})


@login_required
def image(request, pk, step):
    _staff(request.user)
    frame = get_object_or_404(FaceFrame, session_id=pk, step=step)
    if not frame.path:
        raise Http404
    try:
        fh = fa.storage.open(frame.path, "rb")
    except OSError:                                   # the file was lost, for example after a deploy on temporary storage
        raise Http404
    audit_log(request.user, "face_image_opened", f"face:{pk}", f"step {step}")
    resp = FileResponse(fh, content_type="image/jpeg")
    resp["Cache-Control"] = "no-store"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp
    
   
@login_required
def status(request):
    mine = FaceSession.objects.filter(user=request.user)
    last = mine.exclude(status__in=("capturing", "expired")).first()
    return render(request, "face_auth/status.html", {
        "last": last, "state": last.status if last else "none",
        "capturing": mine.filter(status="capturing", expires_at__gt=timezone.now()).exists()})   
     
      
def diagnose(request):
    """Superuser-only. Shows whether the face engine starts on this server, and how much memory it uses."""
    import os
    import platform
    import resource
    import traceback

    from django.conf import settings
    from django.http import Http404, HttpResponse

    from . import engine

    if not (request.user.is_authenticated and request.user.is_superuser):
        raise Http404
    out = [f"python {platform.python_version()} on {platform.platform()}"]
    for lib in ("cv2", "mediapipe", "numpy"):
        try:
            out.append(f"{lib}: {__import__(lib).__version__}")
        except Exception as error:
            out.append(f"{lib}: NOT AVAILABLE ({error})")
    for name in engine.MODELS:
        path = os.path.join(settings.FACE_MODEL_DIR, name)
        out.append(f"model {name}: " + (f"{os.path.getsize(path) // 1024} KB" if os.path.isfile(path) else "MISSING"))
    out.append(f"engine.available(): {engine.available()}")
    try:
        engine._load()
        out.append("models load: OK")
    except Exception:
        out.append("models load: FAILED\n" + traceback.format_exc())
    out.append(f"peak memory so far: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB")
    out.append(f"FACE_ENFORCE={sorted(settings.FACE_ENFORCE)}  liveness={getattr(settings, 'FACE_LIVENESS_MODE', 'off')}")
    return HttpResponse("\n".join(out), content_type="text/plain")
         
    
