from django.contrib.auth import authenticate
from django.db import connection
from django.db.models import Count, Prefetch, Q, Sum
from django.http import JsonResponse
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import services
from .authentication import issue_token, revoke_all
from .errors import Conflict
from .models import Location, Movement, Pallet, PalletStatus, Role, Shuttle, User
from .permissions import CanOperateStock, CanViewDashboard, IsAdmin
from .serializers import (
    LoadSerializer, LocationSerializer, MovementSerializer, PalletSerializer, PasswordSerializer,
    ShuttleSerializer, UnloadSerializer, UserCreateSerializer, UserSerializer, UserUpdateSerializer,
)


def health(request):
    """Unauthenticated readiness probe: proves the process is up and the DB answers."""
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        return JsonResponse({"status": "ok"})
    except Exception:
        return JsonResponse({"status": "unavailable"}, status=503)


def index(request):
    return JsonResponse({"service": "warehouse-api", "health": "/health/"})


# ---------- auth ----------
class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        if not isinstance(request.data, dict):
            raise ValidationError({"detail": "Submit a username and password as a JSON object."})
        username = request.data.get("username")
        password = request.data.get("password")
        if not isinstance(username, str) or not isinstance(password, str) or not username or not password:
            raise ValidationError({"detail": "Username and password are required."})
        user = authenticate(request, username=username, password=password)
        # authenticate() rejects inactive users, so removed users cannot log in.
        if user is None:
            return Response(
                {"code": "invalid_credentials", "message": "Invalid username or password.", "fields": {}},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])
        return Response({"token": issue_token(user), "user": UserSerializer(user).data})


class LogoutView(APIView):
    def post(self, request):
        request.auth.delete()  # this session only; the user's other sessions stay signed in
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    def get(self, request):
        return Response(UserSerializer(request.user).data)


# ---------- warehouse ----------
def locations_queryset():
    stock = Pallet.objects.filter(status=PalletStatus.IN_STOCK).select_related("loaded_by")
    return Location.objects.prefetch_related(Prefetch("pallets", queryset=stock, to_attr="stock"))


class LocationListView(APIView):
    """Whole floor in one small payload; polled by the UI."""

    def get(self, request):
        data = LocationSerializer(locations_queryset().order_by("row", "column"), many=True).data
        occupied = sum(1 for c in data if c["state"] == "occupied")
        return Response({"locations": data, "occupied": occupied, "free": services.STORAGE_CAPACITY - occupied,
                         "server_time": timezone.now()})


class PalletListView(generics.ListAPIView):
    serializer_class = PalletSerializer

    def get_queryset(self):
        qs = Pallet.objects.select_related("loaded_by", "unloaded_by")
        st = self.request.query_params.get("status", "in_stock")
        if st in PalletStatus.values:
            qs = qs.filter(status=st)
        elif st != "all":
            raise ValidationError({"status": ["Use in_stock, unloaded or all."]})
        q = self.request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(Q(pallet_number__icontains=q) | Q(barcode__icontains=q) | Q(product_name__icontains=q)
                           | Q(last_location_code__iexact=q))
        return qs


class PalletDetailView(generics.RetrieveAPIView):
    serializer_class = PalletSerializer
    queryset = Pallet.objects.select_related("loaded_by", "unloaded_by")


class LoadView(APIView):
    permission_classes = [CanOperateStock]

    def post(self, request):
        s = LoadSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        pallet = services.load_pallet(
            user=request.user, pallet_number=d["pallet_number"], barcode=d["barcode"],
            product_name=d["product_name"], quantity=d["quantity"], location_code=d["location"],
        )
        return Response(PalletSerializer(pallet).data, status=status.HTTP_201_CREATED)


class UnloadView(APIView):
    permission_classes = [CanOperateStock]

    def post(self, request, code):
        s = UnloadSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        pallet = services.unload_pallet(user=request.user, location_code=code.upper(), pallet_id=s.validated_data["pallet_id"])
        return Response(PalletSerializer(pallet).data)


class ShuttleView(APIView):
    def get(self, request):
        shuttle = Shuttle.objects.order_by("id").first()
        if shuttle is None:
            raise NotFound("No shuttle is registered.")
        return Response(ShuttleSerializer(shuttle).data)


# ---------- auditor dashboard ----------
class DashboardSummaryView(APIView):
    permission_classes = [CanViewDashboard]

    def get(self, request):
        stock = Pallet.objects.filter(status=PalletStatus.IN_STOCK)
        occupied = stock.count()
        oldest = stock.select_related("loaded_by").order_by("loaded_at").first()
        by_product = list(stock.values("product_name").annotate(pallets=Count("id"), units=Sum("quantity")).order_by("-units")[:5])
        recent = Movement.objects.select_related("user", "pallet")[:10]
        return Response({
            "total_storage": services.STORAGE_CAPACITY,
            "occupied": occupied,
            "free": services.STORAGE_CAPACITY - occupied,
            "utilisation_percent": round(100 * occupied / services.STORAGE_CAPACITY, 1),
            "total_units": stock.aggregate(u=Sum("quantity"))["u"] or 0,
            "distinct_products": stock.values("product_name").distinct().count(),
            "oldest_pallet": PalletSerializer(oldest).data if oldest else None,
            "top_products": by_product,
            "recent_movements": MovementSerializer(recent, many=True).data,
            "as_of": timezone.now(),
        })


class DashboardHistoryView(APIView):
    permission_classes = [CanViewDashboard]

    def get(self, request):
        try:
            days = int(request.query_params.get("days", 7))
        except ValueError:
            raise ValidationError({"days": ["Must be an integer."]})
        if not 1 <= days <= 31:
            raise ValidationError({"days": ["Must be between 1 and 31."]})
        return Response({"days": services.occupancy_history(days),
                         "definition": "Occupied storage locations at 23:59:59 local time of each day; today is live so far.",
                         "time_zone": str(timezone.get_current_timezone())})


class MovementListView(generics.ListAPIView):
    permission_classes = [CanViewDashboard]
    serializer_class = MovementSerializer
    queryset = Movement.objects.select_related("user", "pallet")


# ---------- user administration (admin only) ----------
class UserListCreateView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        return Response(UserSerializer(User.objects.order_by("username"), many=True).data)

    def post(self, request):
        s = UserCreateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response(UserSerializer(s.save()).data, status=status.HTTP_201_CREATED)


def _target_user(pk, *, allow_self_admin=False, actor=None):
    try:
        user = User.objects.get(pk=pk)
    except (User.DoesNotExist, ValueError):
        raise NotFound("User not found.")
    if user.role == Role.ADMIN and not (allow_self_admin and actor and actor.pk == user.pk):
        raise Conflict("Administrator accounts cannot be changed through the API.")
    return user


class UserDetailView(APIView):
    permission_classes = [IsAdmin]

    def patch(self, request, pk):
        user = _target_user(pk)
        s = UserUpdateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        for field, value in s.validated_data.items():
            setattr(user, field, value)
        user.save()
        if not user.is_active:
            revoke_all(user)  # remove access immediately
        return Response(UserSerializer(user).data)


class UserPasswordView(APIView):
    permission_classes = [IsAdmin]

    def post(self, request, pk):
        user = _target_user(pk, allow_self_admin=True, actor=request.user)
        s = PasswordSerializer(data=request.data, context={"target": user})
        s.is_valid(raise_exception=True)
        user.set_password(s.validated_data["password"])
        user.save(update_fields=["password"])
        revoke_all(user)  # force re-login everywhere
        return Response(status=status.HTTP_204_NO_CONTENT)
