from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from .forecast import default_levels_for_title, is_story, levels_for_book
from .models import Book, BookSale, BookStockAddition
from .views import BookDetailView, LibrarySalesReportView


class TeamStoryBookLevelInferenceTests(SimpleTestCase):
    def test_team_story_title_maps_to_matching_teen_level(self):
        self.assertEqual(default_levels_for_title('Story Team 5'), ['teen5'])
        self.assertEqual(default_levels_for_title('Team 12'), ['teen12'])
        self.assertEqual(default_levels_for_title('کتاب داستان تیم ۱۲'), ['teen12'])
        self.assertTrue(is_story(SimpleNamespace(category='other', title='کتاب داستان تیم ۵')))

    @patch('library.forecast.previous_level', side_effect=lambda level: 'teen4' if level == 'teen5' else level)
    def test_story_book_maps_to_the_preceding_level(self, _previous_level):
        book = SimpleNamespace(category='story', forecast_levels='', title='Story Team 5')
        self.assertEqual(levels_for_book(book), ['teen4'])


class BookStockReconciliationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='library_stock_admin', password='test-password', role='admin',
        )
        self.book = Book.objects.create(
            title='کتاب آزمون موجودی', initial_stock=10, current_stock=10,
            unit_price=150000, purchase_price=90000,
        )
        self.factory = APIRequestFactory()

    def patch_stock(self, quantity):
        request = self.factory.patch(
            f'/api/library/books/{self.book.pk}/', {'current_stock': quantity}, format='json',
        )
        force_authenticate(request, user=self.user)
        return BookDetailView.as_view()(request, pk=self.book.pk)

    def get_daily_report(self):
        request = self.factory.get('/api/library/sales-report/', {'period': 'daily'})
        force_authenticate(request, user=self.user)
        return LibrarySalesReportView.as_view()(request)

    def test_confirmed_purchase_percent_persists_after_reloading_book(self):
        request = self.factory.patch(
            f'/api/library/books/{self.book.pk}/', {'purchase_percent': 80}, format='json',
        )
        force_authenticate(request, user=self.user)
        response = BookDetailView.as_view()(request, pk=self.book.pk)

        self.assertEqual(response.status_code, 200)
        self.book.refresh_from_db()
        self.assertEqual(self.book.purchase_percent, 80)

        request = self.factory.get(f'/api/library/books/{self.book.pk}/')
        force_authenticate(request, user=self.user)
        reloaded = BookDetailView.as_view()(request, pk=self.book.pk)
        self.assertEqual(reloaded.status_code, 200)
        self.assertEqual(reloaded.data['purchase_percent'], 80)

    def test_decreased_stock_is_recorded_as_sale_at_sale_price(self):
        response = self.patch_stock(7)

        self.assertEqual(response.status_code, 200)
        self.book.refresh_from_db()
        sale = BookSale.objects.get(book=self.book)
        self.assertEqual(self.book.current_stock, 7)
        self.assertEqual(sale.quantity, 3)
        self.assertEqual(sale.unit_price_at_sale, 150000)
        self.assertEqual(sale.sold_by, self.user)
        self.assertEqual(response.data['inventory_adjustment'], {'type': 'sale', 'quantity': 3, 'unit_price': 150000})
        self.assertFalse(BookStockAddition.objects.filter(book=self.book).exists())
        report = self.get_daily_report()
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.data['total']['quantity'], 3)
        self.assertEqual(report.data['total']['revenue'], 450000)
        self.assertEqual(report.data['days'][0]['quantity'], 3)

    def test_increased_stock_is_recorded_as_stock_purchase(self):
        response = self.patch_stock(13)

        self.assertEqual(response.status_code, 200)
        self.book.refresh_from_db()
        addition = BookStockAddition.objects.get(book=self.book)
        self.assertEqual(self.book.current_stock, 13)
        self.assertEqual(addition.quantity, 3)
        self.assertEqual(addition.unit_purchase_price_at_addition, 90000)
        self.assertEqual(addition.added_by, self.user)
        self.assertEqual(response.data['inventory_adjustment'], {'type': 'addition', 'quantity': 3, 'unit_price': 90000})
        self.assertFalse(BookSale.objects.filter(book=self.book).exists())
        report = self.get_daily_report()
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.data['total']['stock_added_quantity'], 3)
        self.assertEqual(report.data['total']['stock_added_cost'], 270000)
        self.assertEqual(report.data['days'][0]['stock_added_quantity'], 3)

    def test_unchanged_stock_creates_no_financial_transaction(self):
        response = self.patch_stock(10)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(BookSale.objects.filter(book=self.book).exists())
        self.assertFalse(BookStockAddition.objects.filter(book=self.book).exists())

    def test_negative_stock_is_rejected(self):
        response = self.patch_stock(-1)

        self.assertEqual(response.status_code, 400)
        self.book.refresh_from_db()
        self.assertEqual(self.book.current_stock, 10)
